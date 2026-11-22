#version 330 core
layout(location = 0) in vec3 center;
layout(location = 1) in vec3 size_spin;
layout(location = 2) in vec4 color;
layout(location = 3) in float frame;
uniform mat4 view;
uniform mat4 projection;
uniform vec2 grid;
out vec2 uv;
out vec4 tint;

void main() {
    vec2 corner = vec2(gl_VertexID & 1, gl_VertexID >> 1);
    vec2 offset = (corner - 0.5) * size_spin.xy;
    float s = sin(size_spin.z);
    float c = cos(size_spin.z);
    offset = mat2(c, s, -s, c) * offset;
    vec4 pos = view * vec4(center, 1.0);
    pos.xy += offset;
    gl_Position = projection * pos;
    float index = mod(max(floor(frame), 0.0), grid.x * grid.y);
    vec2 tile = vec2(mod(index, grid.x), grid.y - 1.0 - floor(index / grid.x));
    uv = (tile + mix(vec2(0.004), vec2(0.996), corner)) / grid;
    tint = color;
}
