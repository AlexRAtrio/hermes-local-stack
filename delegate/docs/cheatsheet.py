"""Builds hermes-work\\hermes-cheatsheet.pdf in the hermes-local-stack folder (needs reportlab).

    python docs\\cheatsheet.py
"""
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (KeepTogether, PageBreak, Paragraph, Preformatted, SimpleDocTemplate,
                                Spacer, Table, TableStyle)

OUT = str(Path(__file__).resolve().parents[2] / "hermes-work" / "hermes-cheatsheet.pdf")
Path(OUT).parent.mkdir(exist_ok=True)
INK, MUTED, ACCENT = colors.HexColor("#1f2328"), colors.HexColor("#57606a"), colors.HexColor("#6639ba")
CODE_BG, RULE, WARN_BG = colors.HexColor("#f4f1fa"), colors.HexColor("#d8d0e8"), colors.HexColor("#fff8e6")

title = ParagraphStyle("t", fontName="Helvetica-Bold", fontSize=20, leading=24, textColor=INK)
sub = ParagraphStyle("s", fontName="Helvetica", fontSize=9.5, leading=13, textColor=MUTED, spaceAfter=6)
h2 = ParagraphStyle("h2", fontName="Helvetica-Bold", fontSize=12.5, leading=16, textColor=ACCENT,
                    spaceBefore=8, spaceAfter=3)
body = ParagraphStyle("b", fontName="Helvetica", fontSize=8.9, leading=12, textColor=INK, spaceAfter=3)
small = ParagraphStyle("sm", parent=body, fontSize=8.4, leading=11.2, textColor=MUTED)
cell = ParagraphStyle("c", parent=body, spaceAfter=0)
code_style = ParagraphStyle("code", fontName="Courier", fontSize=7.9, leading=10.2, textColor=INK)

W = A4[0] - 32 * mm


def mono(text):
    return f"<font face='Courier'>{escape(text)}</font>"


def code(text):
    t = Table([[Preformatted(text.strip("\n"), code_style)]], colWidths=[W])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), CODE_BG),
        ("BOX", (0, 0), (-1, -1), 0.5, RULE),
        ("LEFTPADDING", (0, 0), (-1, -1), 7), ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    return KeepTogether([t, Spacer(1, 5)])


def table(rows, widths, is_mono=True):
    left = (lambda a: mono(a)) if is_mono else (lambda a: f"<b>{escape(a)}</b>")
    data = [[Paragraph(left(a), cell), Paragraph(b, cell)] for a, b in rows]
    t = Table(data, colWidths=widths)
    t.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 0), (-1, -2), 0.4, RULE),
        ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 2.6), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.6),
    ]))
    return KeepTogether([t, Spacer(1, 4)])


def note(text):
    t = Table([[Paragraph(text, body)]], colWidths=[W])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), WARN_BG),
        ("LINEBEFORE", (0, 0), (0, -1), 2.5, colors.HexColor("#d4a72c")),
        ("LEFTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    return KeepTogether([t, Spacer(1, 5)])


def footer(canvas, doc):
    canvas.saveState()
    canvas.setFont("Helvetica", 7.5)
    canvas.setFillColor(MUTED)
    canvas.drawString(16 * mm, 10 * mm, "Hermes Agent cheat sheet - isolated Docker setup (hermes-box)")
    canvas.drawRightString(A4[0] - 16 * mm, 10 * mm, f"page {doc.page}")
    canvas.restoreState()


s = [
    Paragraph("Hermes Agent cheat sheet", title),
    Paragraph("Hermes runs isolated in the Docker container <b>hermes-box</b>: Qwen3.5 9B on Ollama "
              "(on Windows, GPU), Tavily web search, its own headless browser, a Linux terminal. It can't see "
              "your Windows files, browser logins or home network. Files it downloads or makes for you go to "
              "hermes-work\\downloads in the hermes-local-stack folder, the one shared folder. Setup and details: "
              "delegate\\README.md and docs\\setup.md.", sub),

    Paragraph("1. Start", h2),
    Paragraph("Docker Desktop must be running (it starts when you sign in). Then in any PowerShell window:", body),
    code(r"""
hermes            # interactive session, working folder /opt/data/workspace in the container
hermes status     # check: model = qwen3.5-9b-agent, base URL host.docker.internal:11435
"""),
    Paragraph(f"If {mono('hermes')} is \"not recognized\" or opens the old version, the window predates the "
              "switch; open a new one or refresh it:", small),
    code(r"""
$m = [Environment]::GetEnvironmentVariable('Path','Machine')
$u = [Environment]::GetEnvironmentVariable('Path','User')
$env:Path = "$m;$u"
"""),
    Paragraph("The first answer can take ~20 s more if the model isn't loaded (see section 7). Expect "
              "roughly 10-60 s per agent step on this laptop.", small),

    Paragraph("2. Inside a session", h2),
    table([
        ("/help", "List every command."),
        ("/new [title]", "Start a fresh conversation."),
        ("/retry", "Redo the last reply."),
        ("/undo [N]", "Take back the last N turns."),
        ("/compress", "Summarize older turns when the conversation gets long (64K-token limit)."),
        ("/tools", "See or toggle tools."),
        ("Ctrl+C", "Stop the agent mid-task, then type a correction to steer it."),
    ], [32 * mm, W - 32 * mm]),

    Paragraph("3. From the terminal", h2),
    table([
        ('hermes --continue', "Resume the last session."),
        ('hermes -r <id>', "Resume a specific session (its id is printed on exit)."),
        ('hermes -z "question"', "Ask one question, print the answer, exit."),
        ('hermes --reasoning low', "Less thinking: noticeably faster for simple tasks."),
        ('hermes -t web,file', "Start with only some toolsets enabled."),
        ('hermes tools list', "Show which tools are on or off."),
        ('hermes config edit', "Edit settings (then: docker restart hermes-box)."),
    ], [55 * mm, W - 55 * mm]),
    note("<b>Approvals:</b> Hermes asks before commands it considers risky. Inside the container the worst "
         "case is a broken container (rebuildable), but it can still reach the internet and read its own "
         f"Tavily key, so keep reading the prompts rather than using {mono('--yolo')}."),

    Paragraph("4. Moving files in and out", h2),
    Paragraph("Hermes only sees its own disk. Copy files across with PowerShell (outside Hermes):", body),
    code(r"""
cd hermes-local-stack\hermes-work
docker cp .\page.txt hermes-box:/opt/data/workspace/        # Windows -> Hermes
docker cp hermes-box:/opt/data/workspace/video.mp4 .        # Hermes -> Windows
docker exec hermes-box ls -la /opt/data/workspace           # what's there
"""),
    Paragraph("Or skip files: give Hermes URLs, or paste text into the chat.", small),

    PageBreak(),
    Paragraph("5. Running code", h2),
    Paragraph("Hermes can write and run code in its sandbox, both when you chat with it and in tasks Claude "
              "delegates. Just ask in plain words; it uses its terminal and execute_code tools.", body),
    table([
        ("Available", f"{mono('python3')} + {mono('pip install')} (packages persist between tasks), "
                      f"{mono('node')} + {mono('npm')}, {mono('ffmpeg')}, {mono('git')}, {mono('curl')}. "
                      "No GPU, no root (no apt-get)."),
        ("Good for", "Fetch data and compute or tabulate it; check what a snippet or library version really "
                     "does; parse or convert a downloaded file; quick experiments that need a real interpreter."),
        ("Not for", "Anything needing your files or accounts, a GPU, or long-running jobs (delegated tasks "
                    "stop after 15 minutes)."),
        ("Ask for proof", "\"Show the command you ran and its real output\": the answer then shows what ran, "
                          "not what it expects."),
        ("Results", "Files it writes stay in /opt/data/workspace: copy them out (section 4) or ask for the "
                    "content in the reply."),
    ], [30 * mm, W - 30 * mm], is_mono=False),
    Paragraph("Example prompt:", body),
    code(r"""
Download https://endoflife.date/api/python.json. With Python and pandas (pip install it),
list the release cycles still supported today with their latest patch and days until EOL.
Show the script, the command you ran and its real output.
"""),
    Paragraph("From Claude: ask it to use Hermes for a small code job, e.g. \"have Hermes check how many "
              "rows that CSV at <URL> has per year\". Claude gets the result as text.", small),

    Paragraph("6. Example task: download a video from a page", h2),
    note("<b>Reality check:</b> many players use a " + mono("blob:https://...") + " URL, which only exists "
         "inside the page and can't be downloaded. Give the agent the <b>page URL</b> (yt-dlp handles over a "
         "thousand sites) or the stream URLs from the DevTools <b>Network</b> tab (filter m3u8 / mpd / mp4, "
         "play the video, copy the URLs). Pages behind your logins won't work: the container has none."),
    Paragraph(f"<b>Setup:</b> if you have the page HTML, save it as {mono('hermes-work\\page.txt')} and copy "
              "it in (section 4). FFmpeg is already in the container.", body),
    Paragraph("<b>Prompt to paste:</b>", body),
    code(r"""
page.txt in this folder is the HTML from the browser's Elements panel for a page
with a video. The page URL is <paste URL, or say "unknown">.
Goal: save that video as an .mp4 in ./downloads.

1. Don't read page.txt in full, because it's big. Search it for video sources:
   <video>/<source> tags, .mp4/.m3u8/.mpd URLs, blob: URLs, player config JSON,
   and iframe embeds (YouTube, Vimeo, etc.).
2. Work out what kind of player and stream this is. Use web search for how this
   site or player serves video and which tool handles it. Don't rely on memory alone.
3. Prefer yt-dlp. If it's missing, download the official yt_dlp_linux binary
   from its GitHub releases into ~/.local/bin and make it executable.
   ffmpeg is already installed.
4. Tell me your plan before downloading. At the end, report the file path,
   size and duration.
"""),
    Paragraph("Then copy the result out to Windows:", body),
    code(r"""
docker cp hermes-box:/opt/data/workspace/downloads/. .\hermes-work\downloads
"""),
    table([
        ("Going in circles", "Ctrl+C, then steer it: \"use yt-dlp on the page URL with -F to list formats\"."),
        ("Context too long", "/compress, or /new with a more specific prompt."),
        ("DRM / Widevine", "A real dead end (Netflix and similar services), not a bug."),
        ("Can't reach Ollama", "Check the Windows helper: Start-ScheduledTask hermes-delegate."),
    ], [34 * mm, W - 34 * mm], is_mono=False),
    Paragraph("Only download videos you have the right to save; many sites' terms forbid it.", small),

    PageBreak(),
    Paragraph("7. Console, model, delegation from Claude, upkeep", h2),
    table([
        ("Hermes Console", "Desktop icon <b>Hermes Console</b> (also in the Start menu): status, load / unload, switch "
                           "the model behind Hermes, token savings, logs, and a chat with Hermes that bypasses Claude."),
        ("From Mac / phone", "Tailscale on, signed in to the same account, then open "
                             f"{mono('https://<your-pc>.<your-tailnet>.ts.net:8443')} (private to your account)."),
        ("Icon colour", "Green H = model loaded in RAM, gray H = not. Load / unload in the console's Overview tab, "
                        f"or {mono('.\\warm.ps1 on|off|status')}."),
        ("Claude delegation", "The claude.ai connector sends research and small code tasks to Hermes in this container. "
                              f"Savings report: {mono('.\\usage.ps1')}."),
        ("Logs", f"{mono('docker logs hermes-box')}; Hermes's own: {mono('/opt/data/logs')} in the container; "
                 f"Windows helper: {mono('logs\\host.log')}."),
        ("Restart", f"{mono('docker restart hermes-box')}"),
        ("Update code", f"{mono('docker compose up -d --build')} (data and token survive)."),
    ], [34 * mm, W - 34 * mm], is_mono=False),
    Paragraph("Run those PowerShell commands from the delegate folder.", small),

    Paragraph("8. Where things live", h2), table([
        ("hermes-box:/opt/data", "Hermes's home (volume hermes-data): config, .env with the Tavily key, "
                                 "sessions, memories, logs; working folder in workspace/."),
        ("delegate\\", "Container, MCP server, scripts, README."),
        ("console\\", "The console app."),
        ("lab\\", "Playground for trying and benchmarking models."),
        ("hermes-work\\", "Your Windows-side folder for files going in and out."),
    ], [46 * mm, W - 46 * mm]),
    note(f"<b>Models:</b> Hermes uses {mono('qwen3.5-9b-agent')} (the {mono('qwen3.5:9b')} weights with "
         "a 64K context, text-only); switch it in the console's Model tab. Never pick \"Local models\" in " + mono("hermes model") + " (duplicate downloads), "
         "and don't run the local-llm lab at the same time (Ollama would swap models in and out)."),
]

doc = SimpleDocTemplate(OUT, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm,
                        topMargin=14 * mm, bottomMargin=16 * mm,
                        title="Hermes Agent cheat sheet", author="local setup")
doc.build(s, onFirstPage=footer, onLaterPages=footer)
print(OUT)
