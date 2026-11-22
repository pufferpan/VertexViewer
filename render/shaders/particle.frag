#version 330 core
uniform sampler2D atlas;
in vec2 uv;
in vec4 tint;
out vec4 frag_color;

void main() {
    float coverage = texture(atlas, uv).a;
    frag_color = vec4(tint.rgb, tint.a * coverage);
}
