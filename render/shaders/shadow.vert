#version 330 core
// Depth-only shadow pass (directional key light).
layout(location = 0) in vec3 a_pos;
layout(location = 2) in vec2 a_uv;
#include "skinning.glsl"
out vec2 shadow_uv;
uniform mat4 u_model;
uniform mat4 u_light_vp;
void main()
{
    shadow_uv = a_uv;
    vec3 position = a_pos;
    vec3 normal = vec3(0, 1, 0), tangent = vec3(1, 0, 0);
    skin_vertex(position, normal, tangent);
    gl_Position = u_light_vp * u_model * vec4(position, 1.0);
}
