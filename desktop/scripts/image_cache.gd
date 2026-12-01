extends RefCounted
## Local copies of gallery pictures. A file is downloaded only when this cache has no copy.

const ROOT := "user://cache"


static func thumb_file(rel: String, stamp: String) -> String:
	return ROOT + "/thumbs/" + _name(rel, stamp)


static func full_file(rel: String, stamp: String) -> String:
	return ROOT + "/files/" + _name(rel, stamp)


static func exists(path: String) -> bool:
	return path != "" and FileAccess.file_exists(path)


static func read_bytes(path: String) -> PackedByteArray:
	if not exists(path):
		return PackedByteArray()
	var handle := FileAccess.open(path, FileAccess.READ)
	if handle == null:
		return PackedByteArray()
	return handle.get_buffer(handle.get_length())


static func write_bytes(path: String, bytes: PackedByteArray) -> void:
	if path == "" or bytes.is_empty():
		return
	DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(path.get_base_dir()))
	var handle := FileAccess.open(path, FileAccess.WRITE)
	if handle == null:
		return
	handle.store_buffer(bytes)


static func _name(rel: String, stamp: String) -> String:
	var raw := rel.replace("\\", "/") + "\n" + stamp
	var ctx := HashingContext.new()
	ctx.start(HashingContext.HASH_SHA256)
	ctx.update(raw.to_utf8_buffer())
	return ctx.finish().hex_encode() + ".img"


static func self_test() -> String:
	var path := thumb_file("selftest/sample.png", "v1")
	var payload := PackedByteArray([8, 1, 9, 4])
	write_bytes(path, payload)
	var got := read_bytes(path)
	if got != payload:
		return "cache roundtrip failed"
	if exists(thumb_file("selftest/missing.png", "v1")):
		return "missing cache file reported present"
	if thumb_file("a.png", "1") == thumb_file("a.png", "2"):
		return "a new version reused the old cache file"
	return ""
