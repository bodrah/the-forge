# The Forge Desk (desktop app)

A native Windows / Linux app for The Forge server. It does the same jobs as the
web UI, with the tabs down the left side. You still need the server running.

## Get it

The installer in the repository root downloads a ready build from the latest
GitHub release. You only need this page to build it yourself.

## Build it yourself

1. Install [Godot 4.4 or newer](https://godotengine.org/download) (the standard
   build, not .NET).
2. In Godot: **Editor > Manage Export Templates > Download and Install**.
3. Open this `desktop/` folder as a project (Godot imports the art the first time).
4. **Project > Export**, pick *Windows Desktop* or *Linux*, then **Export Project**.

From the command line (after step 2):

```bash
godot --headless --path desktop --import
godot --headless --path desktop --export-release "Linux" build/linux/ForgeDesk.x86_64
godot --headless --path desktop --export-release "Windows Desktop" build/windows/ForgeDesk.exe
```

Each export is a single file.

## First start

Type the address of your server, for example `http://127.0.0.1:7860`, then sign in
with an account from the server. The address and login are kept in the app's user
folder (Godot `user://`), never in this repository.

## Self-test

```bash
FORGE_DESK_SELFTEST=1 godot --headless --path desktop
```

prints `SELFTEST_OK` when every page builds and the import helpers pass. It never
talks to a real server.
