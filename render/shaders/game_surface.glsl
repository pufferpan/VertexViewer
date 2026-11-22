uniform int u_surface;
uniform float u_specular;
uniform sampler2D u_tex_skin_data, u_tex_skin_micro;
uniform int u_has_skin_data, u_has_skin_micro;
uniform vec4 u_skin_profile, u_skin_map_scale, u_eye_surface;
uniform vec3 u_skin_detail, u_skin_lobes;
uniform float u_iris_radius;
uniform int u_skin_spec_map;
uniform float u_normal_strength;

uniform samplerCube u_environment;
uniform int u_has_probe, u_has_radiance;
uniform float u_probe_last_mip;
uniform vec3 u_diffuse_sh[9];

vec3 probe_direction(vec3 n) {
    return vec3(-n.z, n.x, n.y);
}

vec3 probe_diffuse(vec3 n) {
    vec3 q = probe_direction(n);
    return max(vec3(0), u_diffuse_sh[0] + q.y*u_diffuse_sh[1] + q.z*u_diffuse_sh[2]
        + q.x*u_diffuse_sh[3] + q.x*q.y*u_diffuse_sh[4] + q.y*q.z*u_diffuse_sh[5]
        + (3.0*q.z*q.z - 1.0)*u_diffuse_sh[6] + q.x*q.z*u_diffuse_sh[7]
        + (q.x*q.x - q.y*q.y)*u_diffuse_sh[8]);
}

// Split-sum GGX environment BRDF approximation. Radiance is already prefiltered.
vec3 integrated_specular(vec3 f0, float roughness, float NoV) {
    vec4 r = roughness * vec4(-1, -.0275, -.572, .022) + vec4(1, .0425, 1.04, -.04);
    float a004 = min(r.x*r.x, exp2(-9.28*NoV))*r.x + r.y;
    vec2 ab = vec2(-1.04, 1.04)*a004 + r.zw;
    return max(vec3(0), f0*ab.x + clamp(50.0*f0.g, 0.0, 1.0)*ab.y);
}
