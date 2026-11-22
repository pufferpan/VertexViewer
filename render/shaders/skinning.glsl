layout(location = 5) in vec4 a_joints0;
layout(location = 6) in vec4 a_weights0;
layout(location = 7) in vec4 a_joints1;
layout(location = 8) in vec4 a_weights1;
uniform int u_gpu_skinning;
uniform samplerBuffer u_bones;

mat4 bone_matrix(float joint) {
    int start = int(joint)*4;
    return mat4(texelFetch(u_bones, start), texelFetch(u_bones, start+1),
                texelFetch(u_bones, start+2), texelFetch(u_bones, start+3));
}

void skin_vertex(inout vec3 position, inout vec3 normal, inout vec3 tangent) {
    if (u_gpu_skinning == 0) return;
    mat4 skin = mat4(0.0);
    for (int i=0; i<4; ++i) {
        if (a_weights0[i] != 0.0) skin += bone_matrix(a_joints0[i])*a_weights0[i];
        if (a_weights1[i] != 0.0) skin += bone_matrix(a_joints1[i])*a_weights1[i];
    }
    position = (skin*vec4(position, 1.0)).xyz;
    normal = mat3(skin)*normal;
    tangent = mat3(skin)*tangent;
}
