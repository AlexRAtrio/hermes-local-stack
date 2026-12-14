@echo off
rem "hermes" on Windows = Hermes Agent inside the isolated hermes-box container.
rem It can't see your Windows files, except the shared downloads folder (hermes-work\downloads in the
rem hermes-local-stack folder, or HERMES_DOWNLOADS_DIR), where it saves files for you.
docker exec -it -w /opt/data/workspace hermes-box hermes %*
