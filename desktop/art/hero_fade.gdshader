shader_type canvas_item;

// Cover-crop the hall painting the way the site header does
// (background-position), then mirror it and fade the left edge.
// focus_y 0.24 keeps the face in a short band. 0.50 is a centered crop.
uniform vec2 control_size = vec2(736.0, 176.0);
uniform vec2 tex_size = vec2(1216.0, 832.0);
uniform float focus_x : hint_range(0.0, 1.0) = 0.50;
uniform float focus_y : hint_range(0.0, 1.0) = 0.50;
uniform float edge : hint_range(0.05, 1.0) = 0.62;

void fragment() {
	vec2 box = max(control_size, vec2(1.0));
	vec2 tex = max(tex_size, vec2(1.0));
	float box_aspect = box.x / box.y;
	float img_aspect = tex.x / tex.y;
	vec2 uv = UV;
	if (box_aspect > img_aspect) {
		float visible = img_aspect / box_aspect;
		float y0 = (1.0 - visible) * focus_y;
		uv.y = y0 + UV.y * visible;
	} else {
		float visible = box_aspect / img_aspect;
		float x0 = (1.0 - visible) * focus_x;
		uv.x = x0 + UV.x * visible;
	}
	uv.x = 1.0 - uv.x;
	vec4 tex_color = texture(TEXTURE, uv);
	float mask = smoothstep(0.0, edge, UV.x);
	COLOR = vec4(tex_color.rgb, tex_color.a * mask * COLOR.a);
}
