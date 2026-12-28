## Loads every .gltf/.glb under a folder and fails on any engine error while doing it (warnings pass).
## godot --headless --path <any folder> --script <this file> -- <folder> [<folder>...]   (packs.py load runs it on a pack)
extends SceneTree


class Catch extends Logger:
	var seen: PackedStringArray = []
	var lock := Mutex.new()

	func _log_error(function: String, file: String, line: int, code: String, rationale: String, _notify: bool, type: int, _traces: Array[ScriptBacktrace]) -> void:
		if type == ERROR_TYPE_WARNING:
			return  # importer notes (spec-gloss, second UV map), not a failed image
		lock.lock()
		seen.append("%s %s (%s %s:%d)" % [code, rationale, function, file.get_file(), line])
		lock.unlock()

	func take() -> PackedStringArray:
		lock.lock()
		var out := seen.duplicate()
		seen.clear()
		lock.unlock()
		return out


func _initialize() -> void:
	_run.call_deferred()


func _run() -> void:
	var catch := Catch.new()
	OS.add_logger(catch)
	var files: PackedStringArray = []
	for root in OS.get_cmdline_user_args():
		_find(root, files)
	var bad := 0
	var errors := 0
	for i in files.size():
		var doc := GLTFDocument.new()
		var state := GLTFState.new()
		var err := doc.append_from_file(files[i], state)
		var found := catch.take()
		if err != OK or not found.is_empty():
			bad += 1
			errors += found.size()
			if bad <= 10:
				printerr("check_pack_images: BAD %s err=%d %s" % [files[i], err, found.slice(0, 3)])
		if i % 500 == 499:
			print("check_pack_images: %d/%d, %d bad" % [i + 1, files.size(), bad])
	print("check_pack_images: %d models, %d bad, %d errors" % [files.size(), bad, errors])
	OS.remove_logger(catch)
	quit(1 if bad > 0 or files.is_empty() else 0)


func _find(dir: String, out: PackedStringArray) -> void:
	for f in DirAccess.get_files_at(dir):
		if f.get_extension().to_lower() in ["gltf", "glb"]:
			out.append(dir.path_join(f))
	for d in DirAccess.get_directories_at(dir):
		_find(dir.path_join(d), out)
