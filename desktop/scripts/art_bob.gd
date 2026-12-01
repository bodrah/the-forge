extends Control

var _t := 0.0


func _process(delta: float) -> void:
	if get_child_count() == 0:
		return
	_t += delta
	var child := get_child(0) as Control
	var x := maxf(0.0, (size.x - child.custom_minimum_size.x) * 0.5)
	child.position = Vector2(x, 6.0 + sin(_t * 1.85) * 5.0)
