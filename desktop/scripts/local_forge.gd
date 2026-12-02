extends RefCounted
## Finds The Forge installed on THIS computer and starts it.
## The desktop app is only a remote control. When the server it points at is on
## this PC and does not answer, the login screen uses this to start it.


## Is this address this same computer?
static func is_local(url: String) -> bool:
	var host := url.strip_edges().to_lower()
	for scheme in ["http://", "https://"]:
		if host.begins_with(scheme):
			host = host.substr(scheme.length())
	host = host.split("/")[0]
	if host.begins_with("["):
		host = host.substr(1).split("]")[0]
	elif host.count(":") == 1:
		host = host.split(":")[0]
	return host in ["127.0.0.1", "localhost", "::1", "0.0.0.0"]


## Folders where an installer may have put The Forge. No drive layout is assumed:
## the drives come from the system.
static func candidate_roots() -> Array:
	var out: Array = []
	var env := OS.get_environment("FORGE_DIR")
	if env != "":
		out.append(env)
	# <root>/desktop-app/ForgeDesk.exe -> <root>
	out.append(OS.get_executable_path().get_base_dir().get_base_dir())
	if OS.get_name() == "Windows":
		var home := OS.get_environment("USERPROFILE")
		if home != "":
			out.append(home.path_join("TheForge"))
		for i in DirAccess.get_drive_count():
			out.append(DirAccess.get_drive_name(i).path_join("TheForge"))
	else:
		var home := OS.get_environment("HOME")
		if home != "":
			out.append(home.path_join("the-forge"))
	return out


## The one-click start script of the installed Forge, or "" when none is found.
static func start_script() -> String:
	var name := "Start-TheForge.ps1" if OS.get_name() == "Windows" else "start-the-forge.sh"
	for root in candidate_roots():
		var p := str(root).path_join("server").path_join("scripts").path_join(name)
		if FileAccess.file_exists(p):
			return p
	return ""


## The folder the installer made (it holds server/), or "" when none is found.
static func install_root() -> String:
	var s := start_script()
	return "" if s == "" else s.get_base_dir().get_base_dir().get_base_dir()


## The last lines The Forge wrote to its error log (hidden windows have no screen),
## so a crash shows on the loading screen instead of a silent wait.
static func log_tail(count := 6, names: Array = ["forge.err.log", "forge.log"]) -> String:
	var root := install_root()
	if root == "":
		return ""
	for name in names:
		var p := root.path_join("server").path_join("data").path_join(name)
		if not FileAccess.file_exists(p):
			continue
		var text := FileAccess.get_file_as_string(p)
		var lines: Array = []
		for line in text.split("\n"):
			var t := line.strip_edges()
			if t != "":
				lines.append(t.substr(0, 140))
		if not lines.is_empty():
			return "\n".join(lines.slice(max(0, lines.size() - count)))
	return ""


## When this app ran the start script (msec since the app started), -1 = never.
static var started_msec := -1


## App launch: when the server is on this PC, run the start script ONCE. It
## checks The Forge and ComfyUI: one that is not running is started (the server
## then starts ComfyUI); one that runs is left alone. Nothing is restarted later.
static func launch_check(url: String) -> bool:
	if OS.get_environment("FORGE_DESK_SELFTEST") != "" or not is_local(url):
		return false
	var script := start_script()
	if script == "" or start(script) < 0:
		return false
	started_msec = Time.get_ticks_msec()
	return true


## Did this app already run the start script (then it only waits, never twice)?
static func started() -> bool:
	return started_msec >= 0


## Windows only: when the app closes, stop The Forge and ComfyUI of this install.
## Runs Stop-TheForge.ps1 hidden; it stops only processes that live in the install folder.
static func stop_on_close(url: String) -> bool:
	if OS.get_name() != "Windows" or OS.get_environment("FORGE_DESK_SELFTEST") != "" or not is_local(url):
		return false
	var start := start_script()
	if start == "":
		return false
	var stop := start.get_base_dir().path_join("Stop-TheForge.ps1")
	if not FileAccess.file_exists(stop):
		return false
	return OS.create_process("powershell.exe", ["-NoProfile", "-ExecutionPolicy", "Bypass",
		"-WindowStyle", "Hidden", "-File", stop]) > 0


## The installed Forge's "update without the server" script, or "".
static func update_script() -> String:
	var start := start_script()
	if start == "":
		return ""
	var name := "Update-TheForge.ps1" if OS.get_name() == "Windows" else "update-the-forge.sh"
	var p := start.get_base_dir().path_join(name)
	return p if FileAccess.file_exists(p) else ""


## Run the update script hidden. Returns its pid (wait with OS.is_process_running), or -1.
static func run_update() -> int:
	var script := update_script()
	if script == "" or OS.get_environment("FORGE_DESK_SELFTEST") != "":
		return -1
	if OS.get_name() == "Windows":
		return OS.create_process("powershell.exe", ["-NoProfile", "-ExecutionPolicy", "Bypass",
			"-WindowStyle", "Hidden", "-File", script])
	return OS.create_process("bash", [script])


## Start ComfyUI + The Forge (no browser: the app is the window). Returns the pid, or -1.
static func start(script: String) -> int:
	if OS.get_name() == "Windows":
		return OS.create_process("powershell.exe", ["-NoProfile", "-ExecutionPolicy", "Bypass",
			"-WindowStyle", "Hidden", "-File", script, "-NoBrowser"])
	return OS.create_process("bash", [script, "--no-browser"])


static func self_test() -> String:
	if not is_local("http://127.0.0.1:7860") or not is_local("localhost:7860") or not is_local("http://[::1]:7860/"):
		return "local addresses not seen as local"
	if is_local("http://192.168.1.50:7860") or is_local("https://forge.example.com"):
		return "a remote address was seen as local"
	if candidate_roots().is_empty():
		return "no candidate folders"
	return ""
