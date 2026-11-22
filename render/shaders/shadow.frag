#version 330 core
in vec2 shadow_uv;
uniform sampler2D u_tex_base;
uniform int u_has_base;
uniform int u_alpha_mode;
uniform float u_alpha_cutoff;
uniform float u_alpha;
void main() {
    if (u_alpha_mode == 1) {
        float alpha = u_alpha * (u_has_base == 1 ? texture(u_tex_base, shadow_uv).a : 1.0);
        if (alpha < u_alpha_cutoff) discard;
    }
}
