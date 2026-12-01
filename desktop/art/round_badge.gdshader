shader_type canvas_item;

// Gear and sigil files are square with a near-black field. Shrink the art
// into a disc with a violet ring so it sits on the panel instead of a box.
void fragment() {
	vec2 p = UV - vec2(0.5);
	float d = length(p);
	float inside = smoothstep(0.50, 0.47, d);
	float ring = smoothstep(0.50, 0.485, d) * smoothstep(0.44, 0.455, d);
	vec2 uv = p * 0.9 + vec2(0.5);
	vec4 tex = texture(TEXTURE, uv);
	vec4 violet = vec4(0.545, 0.361, 0.965, 1.0);
	COLOR = mix(tex, violet, ring);
	COLOR.a *= inside * COLOR.a;
}
