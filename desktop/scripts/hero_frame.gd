extends TextureRect

func _ready() -> void:
	resized.connect(_push)
	_push()


func _push() -> void:
	var mat := material as ShaderMaterial
	if mat == null or size.x < 2.0 or size.y < 2.0:
		return
	mat.set_shader_parameter("control_size", size)
	if texture:
		mat.set_shader_parameter("tex_size", texture.get_size())
