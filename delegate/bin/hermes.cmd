@echo off
rem "hermes" on Windows = Hermes Agent inside the isolated hermes-box container.
rem It can't see your Windows files, except C:\src\hermes-work\downloads, where it saves files for you.
rem The old, unisolated install is still in C:\src\hermes-agent\bin (not on PATH).
docker exec -it -w /opt/data/workspace hermes-box hermes %*
