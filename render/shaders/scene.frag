#version 330 core
// ---------------------------------------------------------------------------
// VertexViewer scene fragment shader
//   * Cook-Torrance PBR (GGX + Smith height-correlated visibility + Schlick)
//   * analytic sky IBL approximation (no HDRI needed)
//   * 3 independent directional lights, optional PCF shadow map for the key
//   * stylised modes: toon / posterize / neon / blueprint / clay
// Tone mapping + sRGB conversion happen later, in post.frag.
// ---------------------------------------------------------------------------
in vec3 v_wpos;
in float v_bind_height;
in vec3 v_nrm;
in vec2 v_uv;
in vec2 v_uv1;
in vec3 v_tan;
in float v_tanw;

layout(location=0) out vec4 fragColor;
layout(location=1) out vec4 skinLight;
layout(location=2) out vec4 skinPath;
#include "game_surface.glsl"

const float PI = 3.14159265359;

uniform int   u_style;

// ---- material
uniform vec4  u_base_color;
uniform vec3  u_emissive;
uniform float u_metallic;
uniform float u_roughness;
uniform int   u_metal_mode;      // 0 = 用 MRA 贴图的 R 通道，1 = 用 u_metallic（用户拖动滑杆）
uniform int   u_rough_mode;      // 0 = 用 MRA 贴图的 G 通道，1 = 用 u_roughness
uniform float u_ao;
uniform int   u_alpha_mode;  // opaque / masked / translucent
uniform bool  u_two_sided;
uniform float u_alpha_cutoff;
uniform int   u_has_base;
uniform int   u_has_normal;
uniform int   u_normal_xy;     // NCE / BC5 stores normal XY; B contains other data
uniform int   u_has_orm;
uniform int   u_has_emissive;
uniform sampler2D u_tex_base;
uniform sampler2D u_tex_normal;
uniform sampler2D u_tex_orm;
uniform sampler2D u_tex_emissive;
uniform sampler2D u_tex_effect_mask;
uniform sampler2D u_tex_effect_pattern;
uniform int u_has_effect_mask;
uniform int u_has_effect_pattern;
uniform int u_effect_mode;
uniform int u_effect_channel;
uniform float u_effect_time;
uniform vec3 u_effect_emission;
uniform vec3 u_effect_flow_color;
uniform vec3 u_effect_edge_color;
uniform vec4 u_effect_motion;
uniform vec4 u_effect_shape;
uniform vec4 u_effect_crystal;
uniform vec3 u_effect_screen;
uniform int u_weapon_event;
uniform float u_weapon_event_time;
uniform float u_effect_start;
uniform int u_effect_loop;
uniform int u_effect_frame;
uniform vec2 u_effect_frame_range;
uniform int u_effect_digits;
uniform int u_panel_kind;
uniform float u_panel_time;
uniform vec4 u_panel_view; // zoom, horizontal pan, vertical pan, brightness
uniform vec4 u_panel_control;
uniform vec4 u_panel_layer1;
uniform vec4 u_panel_layer2;
uniform vec4 u_panel_layer3;
uniform int u_hair;
uniform int u_hair_dye_baked;
uniform int u_hair_dye_channel;
uniform int u_hair_coverage;
uniform int u_has_hair_data;
uniform int u_has_hair_mask;
uniform int u_has_hair_color;
uniform sampler2D u_tex_hair_data;
uniform sampler2D u_tex_hair_mask;
uniform sampler2D u_tex_hair_color;
uniform float u_hair_brightness;
uniform float u_hair_specular;
uniform float u_hair_scatter_root;
uniform float u_hair_scatter_tip;
uniform float u_hair_backlit;
uniform float u_hair_dye_level;
uniform float u_hair_dye_intensity;
uniform float u_hair_dye_roughness;
uniform vec3 u_hair_tangent;
uniform vec3 u_hair_dye_color;
uniform vec3 u_hair_root_color;
uniform vec3 u_hair_tip_color;
uniform vec2 u_hair_shift;
uniform vec2 u_hair_root;
uniform vec4 u_hair_depth;
uniform float u_hair_ao_gain;

// ---- camera
uniform vec3 u_cam_pos;

// ---- lights (index 0 = key, 1 = fill, 2 = rim)
uniform vec3  u_light_dir[3];
uniform vec3  u_light_color[3];
uniform float u_light_angle[3];
uniform vec3  u_amb_top;
uniform vec3  u_amb_bottom;
uniform float u_env_intensity;

// ---- shadow
uniform int       u_shadow_enabled;
uniform mat4      u_light_vp;
uniform sampler2D u_shadow_map;
uniform float     u_shadow_texel;
uniform float     u_shadow_radius;   // 阴影相机覆盖的世界半径（算偏移用）

// ---- style parameters
uniform float u_rim_strength;
uniform vec3  u_rim_color;
uniform float u_posterize_levels;
uniform float u_hue_shift;
uniform vec3  u_style_color;
uniform float u_grid_scale;
uniform float u_time;
uniform float u_saturation;

// ---------------------------------------------------------------------------
// helpers
// ---------------------------------------------------------------------------
float d_ggx(float NoH, float a)
{
    float a2 = a * a;
    float d = NoH * NoH * (a2 - 1.0) + 1.0;
    return a2 / (PI * d * d + 1e-7);
}

float v_smith_joint(float NoV, float NoL, float a)
{
    float a2 = a * a;
    float gv = NoL * sqrt(NoV * NoV * (1.0 - a2) + a2);
    float gl = NoV * sqrt(NoL * NoL * (1.0 - a2) + a2);
    return 0.5 / (gv + gl + 1e-7);
}

vec3 f_schlick(vec3 f0, float u)
{
    return f0 + (1.0 - f0) * pow(1.0 - u, 5.0);
}

// Two shifted longitudinal lobes follow the strand, rather than a plastic
// surface's GGX normal. This is a desktop approximation, not UE's Marschner BSDF.
float hair_lobe(vec3 H, vec3 strand, vec3 N, float shift, float rough)
{
    vec3 axis = normalize(strand + N*shift);
    float d = clamp(dot(axis, H), -1.0, 1.0);
    float exponent = clamp(2.0/(rough*rough + .001), 2.0, 160.0);
    return pow(max(1.0-d*d, 0.0), exponent*.5);
}

// Analytic environment: sky dome gradient + per-light sun glow.
vec3 sky_color(vec3 d)
{
    float h = clamp(d.y * 0.5 + 0.5, 0.0, 1.0);
    vec3 horizon = mix(u_amb_bottom, u_amb_top, 0.55);
    vec3 zenith  = u_amb_top * 1.6;
    vec3 c = mix(horizon, zenith, smoothstep(0.45, 1.0, h));
    c = mix(u_amb_bottom * 0.5, c, smoothstep(-0.35, 0.05, d.y));
    for (int i = 0; i < 3; ++i) {
        float sd = max(dot(d, u_light_dir[i]), 0.0);
        c += u_light_color[i] * pow(sd, 24.0) * 0.35;
    }
    return c * u_env_intensity;
}

vec3 env_specular(vec3 r, float rough)
{
    vec3 sharp = sky_color(normalize(r));
    vec3 avg = (u_amb_top + u_amb_bottom) * 0.5 * u_env_intensity;
    return mix(sharp, avg, smoothstep(0.10, 0.95, rough));
}

float shadow_factor(vec3 wp, vec3 N, float NoL)
{
    if (u_shadow_enabled == 0) return 1.0;
    // 法线方向按「阴影贴图一个像素在世界里多大」偏移：
    // 早期用的是固定 0.003，模型一大（载具/集装箱）就不够，曲面上一片一片的
    // 方块状脏影（shadow acne），模型一小又偏得过头。这里跟 texel 走，
    // 再叠一点斜率偏移，曲面就干净了。
    float texel_world = 2.0 * u_shadow_radius * u_shadow_texel;
    vec3 n_off = N * max(texel_world * 1.6, 0.0008);
    vec4 lp = u_light_vp * vec4(wp + n_off, 1.0);
    vec3 proj = lp.xyz / lp.w;
    proj = proj * 0.5 + 0.5;
    if (proj.z >= 1.0 || proj.x <= 0.0 || proj.x >= 1.0 || proj.y <= 0.0 || proj.y >= 1.0)
        return 1.0;
    float slope = clamp(1.0 - NoL, 0.0, 1.0);
    float bias = (.45 + 1.1 * slope) * u_shadow_texel;
    // 3x3 太硬，边上是「台阶块」；扩成 5x5 的四角采样 + 对角线模糊，
    // 采样数还是 9 个，但落点错开，块状感基本看不出来。
    const vec2 taps[9] = vec2[9](
        vec2(0.0, 0.0),
        vec2(-1.5, -0.5), vec2(1.5, -0.5), vec2(-1.5, 0.5), vec2(1.5, 0.5),
        vec2(-0.5, -1.5), vec2(0.5, -1.5), vec2(-0.5, 1.5), vec2(0.5, 1.5));
    float sum = 0.0;
    for (int i = 0; i < 9; ++i) {
        float d = texture(u_shadow_map, proj.xy + taps[i] * u_shadow_texel).r;
        sum += (proj.z - bias > d) ? 0.0 : 1.0;
    }
    return sum / 9.0;
}

vec3 hue_rotate(vec3 c, float a)
{
    const vec3 k = vec3(0.57735027);
    float ca = cos(a);
    float sa = sin(a);
    return c * ca + cross(k, c) * sa + k * dot(k, c) * (1.0 - ca);
}

// ---------------------------------------------------------------------------
// Game UV and atlas rows start at the top. Convert once, at the sampler.
vec2 panelGL(vec2 uv) { return vec2(uv.x, 1.0 - uv.y); }
vec2 panelTile(vec2 uv, vec2 grid, float frame, ivec2 size) {
    grid = max(grid, vec2(1.0));
    vec2 inset = min(vec2(.49), .5 * grid / vec2(size));
    vec2 tile = vec2(mod(frame, grid.x), floor(frame / grid.x));
    return panelGL((tile + clamp(uv, inset, 1.0-inset)) / grid);
}
vec2 panelLayer(vec2 uv, vec4 st) {
    return (uv - .5 - st.zw) / max(abs(st.xy), vec2(.0001)) + .5;
}
float insidePanel(vec2 uv) {
    return float(all(greaterThanEqual(uv, vec2(0))) && all(lessThanEqual(uv, vec2(1))));
}
float monitorCoverage(vec2 originalUV) {
    vec2 uv = panelGL(originalUV);
    float t = u_panel_time;
    vec2 y = panelLayer(uv,u_panel_layer1), z = panelLayer(uv,u_panel_layer2), w = panelLayer(uv,u_panel_layer3);
    float green = texture(u_tex_effect_pattern, panelGL(fract(y+vec2(t*u_effect_motion.x,0)))).g * insidePanel(y);
    float blue = texture(u_tex_effect_pattern, panelGL(fract(z+vec2(t*u_effect_motion.y,0)))).b * insidePanel(z);
    float alpha = texture(u_tex_effect_pattern, panelGL(fract(w+vec2(t*u_effect_motion.z,0)))).a * insidePanel(w);
    return max(max(texture(u_tex_effect_pattern, originalUV).r, green), max(blue, alpha));
}
vec3 panelColor(vec2 originalUV, float coverage) {
    vec2 uv = panelGL(originalUV);
    float t = u_panel_time;
    if (u_panel_kind == 0) {
        vec2 mapUV = (uv-.5)/max(.001, u_panel_view.x) + .5 + u_panel_view.yz;
        vec3 map = texture(u_tex_effect_pattern, panelGL(clamp(mapUV, 0.0, 1.0))).rgb;
        float cells = u_panel_control.x;
        float detail = 1.0 - smoothstep(.25, 1., max(fwidth(uv.x), fwidth(uv.y))*cells);
        float led = .5 + .5*cos(uv.x*cells*6.283)*cos(uv.y*cells*6.283);
        return map * mix(1., mix(u_panel_control.y, u_panel_control.z, led), detail);
    }
    if (u_panel_kind <= 3) {
        if (u_panel_kind == 2 && u_panel_control.x >= .5 && length(fwidth(v_uv1)) > .000001)
            uv = panelGL(v_uv1);
        uv = uv*u_effect_shape.xy + u_effect_shape.zw;
        if (u_panel_kind != 2 && u_has_effect_mask == 1 && u_panel_control.x >= .5) {
            vec2 grid = max(u_panel_control.zw, vec2(1));
            float frame = floor(clamp(u_panel_control.y, 0., 1.)*(grid.x*grid.y-1.));
            return texture(u_tex_effect_mask, panelTile(uv, grid, frame, textureSize(u_tex_effect_mask,0))).rgb;
        }
        vec2 grid = u_effect_screen.xy;
        float frame = mod(floor(t*u_effect_screen.z), grid.x*grid.y);
        return texture(u_tex_effect_pattern, panelTile(uv, grid, frame, textureSize(u_tex_effect_pattern,0))).rgb;
    }
    if (u_panel_kind == 4) {
        return u_effect_emission * coverage;
    }
    vec3 bg = texture(u_tex_base, originalUV).rgb;
    if (u_panel_kind == 5) {
        vec2 lungs = panelLayer(uv,u_panel_layer1);
        lungs = (lungs-.5)/(1.+.04*sin(6.283*t*u_effect_motion.x))+.5;
        vec4 overlay = texture(u_tex_effect_pattern, panelGL(clamp(lungs,0.,1.)));
        bg = mix(bg,overlay.rgb,insidePanel(lungs)*overlay.a);
        vec2 chart = panelLayer(uv,u_panel_layer2), numbers = panelLayer(uv,u_panel_layer3);
        float wave = texture(u_tex_effect_mask,panelGL(fract(chart+vec2(t*u_effect_motion.x,0)))).g;
        float digit = texture(u_tex_effect_mask,panelGL(vec2(.5*(numbers.x+mod(floor(t*u_effect_motion.y),2.)), numbers.y))).r;
        return bg + vec3(wave*insidePanel(chart)+digit*insidePanel(numbers));
    }
    float column = clamp(floor(uv.x*6.),0.,5.);
    int i = int(column);
    float value = i < 4 ? u_panel_layer1[i] : u_panel_layer2[i-4];
    vec2 cell = vec2(fract(uv.x*6.), (uv.y-.28)/.42);
    vec3 digit = texture(u_tex_effect_pattern, panelTile(cell, vec2(12,1), clamp(round(value),0.,11.), textureSize(u_tex_effect_pattern,0))).rgb;
    return (bg+insidePanel(cell)*digit)*u_panel_layer2.z;
}

void main()
{
    skinLight = vec4(0);
    skinPath = vec4(0);
    // UV belongs to the vertex. Winding must never change texture coordinates.
    vec2 v_uv_f = v_uv;
    vec3 N = normalize(v_nrm);
    vec3 V = normalize(u_cam_pos - v_wpos);
    // UE assets use mixed winding; orient the actual normal for two-sided light.
    if (u_two_sided && dot(N, V) < 0.0) N = -N;

    // ---- tangent frame (needed by the normal map)
    vec3 tangent = v_tan - N * dot(N, v_tan);
    if (dot(tangent, tangent) < 1e-8) {
        tangent = cross(abs(N.y) < 0.99 ? vec3(0, 1, 0) : vec3(1, 0, 0), N);
    }
    vec3 T = normalize(tangent);
    vec3 B = cross(N, T) * (v_tanw < 0.0 ? -1.0 : 1.0);

    bool textured = (u_style != 4 && u_style != 5);   // blueprint / clay ignore maps

    vec3  albedo   = u_base_color.rgb;
    float alpha    = u_base_color.a;
    float skinMask = 1.0;
    float dielectric = clamp(u_specular, 0.0, 1.0);
    float metal    = clamp(u_metallic, 0.0, 1.0);
    float rough    = clamp(u_roughness, 0.02, 1.0);
    float ao       = clamp(u_ao, 0.0, 1.0);
    vec3  emissive = u_emissive;
    bool packedPanel = textured && u_effect_mode == 10 && u_panel_kind == 4 && u_has_effect_pattern == 1;
    float panelCoverage = packedPanel ? monitorCoverage(v_uv_f) : 1.;

    if (u_has_base == 1 && (textured || u_hair == 1)) {
        vec4 t = texture(u_tex_base, v_uv_f);
        if (textured) albedo *= t.rgb;
        skinMask = t.a;
        alpha *= packedPanel ? panelCoverage : t.a;
    }
    vec4 hair_data = vec4(.5, 1.0, .5, 1.0);
    bool hair = u_hair == 1 && textured;
    if (hair) {
        if (u_has_hair_data == 1) {
            hair_data = texture(u_tex_hair_data, v_uv_f);
            hair_data.b = clamp(pow(hair_data.b, max(.001, u_hair_root.x)) * u_hair_root.y, 0.0, 1.0);
            float depth = pow(hair_data.g, max(.001, u_hair_depth.x)) * u_hair_depth.y;
            ao = clamp(mix(u_hair_depth.z, u_hair_depth.w, clamp(depth, 0.0, 1.0)) * u_hair_ao_gain, 0.0, 1.0);
        }
        vec3 strand_color = mix(u_hair_root_color, u_hair_tip_color, hair_data.b);
        if (u_has_hair_color == 1) {
            albedo = texture(u_tex_hair_color, v_uv1).rgb * strand_color;
        }
        if (u_has_hair_mask == 1) {
            float mask = texture(u_tex_hair_mask, v_uv1)[u_hair_dye_channel];
            mask = clamp(pow(max(mask, 0.0), max(u_hair_dye_level, .001))*u_hair_dye_intensity, 0.0, 1.0);
            if (u_hair_dye_baked == 0) albedo = mix(albedo, u_hair_dye_color * strand_color, mask);
            if (u_rough_mode == 0) rough = mix(rough, clamp(u_hair_dye_roughness, .02, 1.0), mask);
        }
        albedo *= max(u_hair_brightness, 0.0);
    }
    if (u_alpha_mode == 0) alpha = 1.0;
    if (textured && u_surface == 3) {
        fragColor = vec4(albedo, alpha);
        return;
    }
    if (u_alpha_mode == 1) {
        if (u_hair == 1 && u_hair_coverage == 1) {
            // Preserve intermediate strand coverage at close range as well as
            // on minified cards. Four MSAA samples represent four coverage levels.
            if (alpha <= 0.0) discard;
            float rolloff = max(.001, min(.5, 2.0*min(u_alpha_cutoff, 1.0-u_alpha_cutoff)));
            alpha = clamp((alpha-u_alpha_cutoff)/max(fwidth(alpha), rolloff)+.5, 0.0, 1.0);
            if (alpha <= 0.0) discard;
        } else {
            if (alpha < u_alpha_cutoff) discard;
            alpha = 1.0;
        }
    }
    if (textured && u_has_normal == 1) {
        vec3 nt = texture(u_tex_normal, v_uv_f).xyz * 2.0 - 1.0;
        if (u_normal_xy == 1) {
            nt.z = sqrt(max(1.0 - dot(nt.xy, nt.xy), 1e-4));
        }
        if (u_surface == 1) nt.xy *= u_normal_strength;
        if (u_surface == 1 && u_has_skin_micro == 1) {
            vec2 detail = texture(u_tex_skin_micro, v_uv_f * u_skin_detail.x).rg * 2.0 - 1.0;
            // Whiteout blending keeps the face normal and adds the tiled pore slopes.
            nt = normalize(vec3(nt.xy + detail * u_skin_detail.y, max(nt.z, .001)));
        }
        vec3 tn = normalize(T * nt.x + B * nt.y + N * nt.z);
        N = tn;
    }
    float NoV = clamp(dot(N, V), 1e-4, 1.0);
    vec3 strand = T*u_hair_tangent.x + B*u_hair_tangent.y + N*u_hair_tangent.z;
    strand = dot(strand, strand) > 1e-8 ? normalize(strand) : B;
    if (textured && u_has_orm == 1) {
        // 该游戏的打包贴图叫 MRA：R=Metallic  G=Roughness  B=AmbientOcclusion
        // （实测：聚合物弹匣 R≈0.17 / 金属炮塔 R≈0.0，都符合「R 是金属度」；
        //  若按 UE 的 ORM=R,AO 读，AO 会低到 0.05 把模型压成全黑。）
        vec3 mra = texture(u_tex_orm, v_uv_f).rgb;
        if (u_metal_mode == 0) metal = clamp(mra.r, 0.0, 1.0);
        if (u_rough_mode == 0) rough = clamp(mra.g, 0.03, 1.0);
        ao = clamp(mra.b, 0.0, 1.0);
    }
    if (textured && u_surface == 1) {
        if (u_metal_mode == 0) metal = 0.0;
        if (u_has_skin_data == 1) {
            vec4 csar = texture(u_tex_skin_data, v_uv_f);
            float cavity = mix(1.0, csar.r, clamp(u_skin_map_scale.x, 0.0, 1.0));
            if (u_skin_spec_map == 1)
                dielectric = clamp(pow(max(csar.g, .0001), max(u_skin_map_scale.z, .001))
                                   * u_skin_map_scale.y, 0.0, 1.0);
            dielectric *= cavity;
            albedo *= mix(1.0, cavity, clamp(u_skin_map_scale.w, 0.0, 1.0));
            // The loader resolves roughness limits, AO and switches into the MRA.
        }
    } else if (textured && u_surface == 2) {
        float edge = length(v_uv - vec2(.5)) - u_iris_radius;
        float iris = 1.0 - smoothstep(-.003, .003, edge);
        if (u_rough_mode == 0) rough = clamp(mix(u_eye_surface.x, u_eye_surface.y, iris), .03, 1.0);
        dielectric = clamp(mix(u_eye_surface.z, u_eye_surface.w, iris), 0.0, 1.0);
    } else if (textured && u_surface == 4) {
        albedo = vec3(0.0);
        alpha = max(alpha, pow(1.0 - NoV, 5.0));
    }
    if (textured && u_has_emissive == 1) {
        emissive = texture(u_tex_emissive, v_uv_f).rgb * u_emissive;
    }
    if (textured && u_effect_mode != 0) {
        vec2 uv = v_uv_f;
        vec4 mask = u_has_effect_mask == 1 ? texture(u_tex_effect_mask, uv) : vec4(0.0);
        float region = mask[u_effect_channel];
        float t = u_weapon_event == 1 ? max(0.0, u_weapon_event_time - u_effect_start) : u_effect_time;
        float rim = pow(1.0 - NoV, 3.0);
        if (u_effect_mode == 1 && u_has_effect_mask == 1) {
            vec2 moving = uv * u_effect_shape.xy - u_effect_motion.xy * t;
            float band = fract(moving.x + moving.y * 0.4);
            float flow = u_has_effect_pattern == 1 ? texture(u_tex_effect_pattern, moving).r
                                                  : 1.0 - abs(2.0 * band - 1.0);
            flow = smoothstep(u_effect_shape.z, max(u_effect_shape.z + .001, u_effect_shape.w), flow);
            float flash = u_effect_motion.z > 0.0 ?
                          .48 + .52 * pow(0.5 + 0.5 * sin(t * u_effect_motion.z * 6.283 + uv.x * 7.0), 3.0)
                          : 1.0;
            emissive = (u_effect_emission * flash + u_effect_flow_color * flow
                        + u_effect_edge_color * rim) * region;
        } else if (u_effect_mode == 2 && u_has_effect_pattern == 1) {
            vec2 wave = sin(vec2(uv.y, uv.x) * 19.0 + t * vec2(2.1, 1.6));
            vec2 p = uv + wave * u_effect_motion.w;
            float large = texture(u_tex_effect_pattern,
                          p * u_effect_shape.x - t * u_effect_motion.xy).r;
            float small = texture(u_tex_effect_pattern,
                          p * u_effect_shape.y + t * u_effect_motion.yx).g;
            float bubbles = clamp(large * u_effect_shape.z + small * u_effect_shape.w, 0.0, 1.5);
            emissive = u_effect_emission * (.17 + bubbles + rim * .25);
            albedo = min(u_effect_emission * .25, vec3(1.0));
            alpha *= clamp(.40 + bubbles * .45 + rim * .24, 0.0, .97);
        } else if (u_effect_mode == 3 && u_has_effect_pattern == 1) {
            vec2 grid = max(vec2(1.0), u_effect_screen.xy);
            float frame = floor(t * u_effect_screen.z);
            float count = u_effect_frame_range.y > 0.0 ? u_effect_frame_range.y : grid.x * grid.y;
            frame = u_effect_frame_range.x + (u_effect_loop == 1 ? mod(frame, count) : min(frame, count - 1.0));
            if (u_effect_frame >= 0) frame = float(u_effect_frame);
            if (u_effect_digits > 1) {
                float column = clamp(uv.x, 0.0, .9999) * float(u_effect_digits);
                if (floor(column) < float(u_effect_digits - 1)) frame = 0.0;
                uv.x = fract(column);
            }
            vec2 tile = vec2(mod(frame, grid.x), floor(frame / grid.x));
            vec4 pixel = texture(u_tex_effect_pattern, (clamp(uv, 0.0, .9999) + tile) / grid);
            vec3 tint = max(u_effect_emission, vec3(.25));
            albedo = pixel.rgb;
            emissive = pixel.rgb * tint;
            if (u_alpha_mode == 2) alpha *= pixel.a;
        } else if (u_effect_mode == 4) {
            emissive = u_effect_edge_color * rim * .60 + u_effect_emission * mask.r;
            alpha *= clamp(.12 + rim * .57 + mask.r * .24, 0.0, .95);
        } else if (u_effect_mode == 5 && u_has_effect_pattern == 1) {
            // Polaris inlay: color atlas with a height channel, sampled in linear light.
            vec2 drift = uv * u_effect_shape.x + t * u_effect_motion.xy;
            vec2 viewTS = vec2(dot(V, T), dot(V, B));
            float height = texture(u_tex_effect_pattern, drift).a;
            vec2 offset = viewTS * (height - .5) * u_effect_motion.w * .04;
            vec4 sky = texture(u_tex_effect_pattern, drift + offset);
            float stars = texture(u_tex_effect_pattern, drift * u_effect_shape.y + offset).a;
            float light = clamp((sky.a - .5) * (1.0 + u_effect_shape.z) + .5, 0.0, 1.0);
            albedo = mix(albedo, sky.rgb, region);
            emissive = region * sky.rgb * (1.0 + u_effect_shape.w * (light + stars));
        } else if (u_effect_mode == 6 && u_has_effect_pattern == 1) {
            // Packed fracture detail (B) moves underneath the emissive region (R).
            vec2 parallax = vec2(dot(V, T), dot(V, B)) * .04 * u_effect_motion.w;
            float rotation = 6.283185 * u_effect_crystal.z;
            mat2 rotateUV = mat2(cos(rotation), sin(rotation), -sin(rotation), cos(rotation));
            vec2 moving = rotateUV * ((uv - .5) * u_effect_shape.x) + .5 + parallax + t * u_effect_motion.xy;
            float crystal = texture(u_tex_effect_pattern, moving).b;
            float scan = .5 + .5 * cos(6.283185 * (uv.y - t * u_effect_motion.z));
            float inner = mix(u_effect_crystal.x, u_effect_crystal.y, crystal);
            float scatter = pow(crystal, max(.01, u_effect_crystal.w));
            emissive = region * (u_effect_emission * inner + u_effect_flow_color * scatter *
                                 mix(u_effect_shape.y, u_effect_shape.z, scan));
        } else if (u_effect_mode == 7) {
            float phase = fract(t * u_effect_motion.x + u_effect_motion.w);
            float localPhase = (u_effect_shape.w - v_bind_height) * u_effect_shape.z;
            float distanceToScan = abs(fract(mask.r + localPhase - phase + .5) - .5);
            float scan = 1.0 - smoothstep(0.0, max(.001, u_effect_shape.x), distanceToScan);
            emissive = u_effect_emission * pow(region, max(.01, u_effect_shape.y)) * scan;
        } else if (u_effect_mode == 8) {
            float radius = length(uv - u_effect_shape.yz);
            float ring = .5 + .5 * cos(6.283185 * (radius * u_effect_shape.x - t * u_effect_motion.x));
            float grain = u_has_effect_pattern == 1 ? texture(u_tex_effect_pattern, uv * u_effect_shape.w).r : 1.0;
            emissive = u_effect_emission * region * ring * mix(.5, 1.0, grain);
        } else if (u_effect_mode == 9 && u_has_effect_pattern == 1) {
            vec2 viewTS = vec2(dot(V, T), dot(V, B));
            vec2 innerUV = uv * u_effect_shape.x + viewTS * u_effect_motion.w + t * u_effect_motion.xy;
            float inner = texture(u_tex_effect_pattern, innerUV)[int(u_effect_shape.y)];
            float facet = smoothstep(u_effect_shape.z, max(u_effect_shape.z + .001, u_effect_shape.w), inner);
            emissive = region * mix(u_effect_emission, u_effect_edge_color, facet);
        } else if (u_effect_mode == 10 && u_has_effect_pattern == 1) {
            emissive = panelColor(uv, panelCoverage) * max(0.0, u_panel_view.w);
            albedo = vec3(.012);
        }
        // Keep HDR highlights while preserving detail on high-gain light strips.
        float peak = max(emissive.r, max(emissive.g, emissive.b));
        emissive /= 1.0 + max(peak - 1.0, 0.0) * .22;
    }

    // -----------------------------------------------------------------------
    // Cook-Torrance PBR
    // -----------------------------------------------------------------------
    vec3  f0      = mix(vec3(0.08 * dielectric), albedo, metal);
    float NoVc    = max(NoV, 1e-4);
    vec3  diffuse = vec3(0.0);
    vec3  spec    = vec3(0.0);
    float key_shadow = 1.0;

    for (int i = 0; i < 3; ++i) {
        vec3  L    = normalize(u_light_dir[i]);
        float NoL  = max(dot(N, L), 0.0);
        if (hair) {
            vec3 H = normalize(L+V);
            float card_light = dot(N, L);
            float facing = abs(card_light);
            float sh = i == 0 ? shadow_factor(v_wpos, card_light < 0.0 ? -N : N, facing) : 1.0;
            if (i == 0) key_shadow = sh;
            float strandLight = dot(strand, L);
            float cylinder = sqrt(max(1.0-strandLight*strandLight, 0.0));
            float scatter = clamp(mix(u_hair_scatter_root, u_hair_scatter_tip, hair_data.b), 0.0, 1.0);
            float back = pow(max(dot(-L, V), 0.0), 8.0)*max(u_hair_backlit, 0.0);
            diffuse += albedo*(cylinder*(.38 + .32*facing) + scatter*.24 + back)*u_light_color[i]*sh/PI;
            float primary = hair_lobe(H, strand, N, u_hair_shift.x, rough);
            float secondary = hair_lobe(H, strand, N, u_hair_shift.y, clamp(rough*1.5, .03, 1.0));
            float fresnel = mix(.035, .15, pow(1.0 - max(dot(V,H), 0.0), 5.0));
            float reflectance = fresnel * clamp(u_hair_specular, 0.0, 1.0);
            spec += (primary + sqrt(max(albedo, vec3(0.0)))*secondary*.5)
                    * reflectance * cylinder * (.3+.7*facing) * u_light_color[i] * sh;
            continue;
        }
        if (NoL <= 0.0) continue;
        vec3  H    = normalize(L + V);
        float NoH  = max(dot(N, H), 0.0);
        float VoH  = max(dot(V, H), 0.0);
        // GGX takes alpha = perceptual roughness squared. Feeding roughness
        // directly into it spreads a pale highlight across the whole surface.
        float alpha_ggx = rough * rough;
        float a    = clamp(sqrt(alpha_ggx * alpha_ggx
                               + u_light_angle[i] * u_light_angle[i]), 0.035, 1.0);
        float D    = d_ggx(NoH, a);
        float Vis  = v_smith_joint(NoVc, NoL, a);
        vec3  F    = f_schlick(f0, VoH);
        vec3  rad  = u_light_color[i];
        float sh   = (i == 0) ? shadow_factor(v_wpos, N, NoL) : 1.0;
        if (i == 0) key_shadow = sh;
        diffuse += albedo * (vec3(1.0) - F) * (1.0 - metal)
                   * NoL * rad * sh * (1.0 / PI);
        float specTerm = D * Vis;
        if (u_surface == 1 && textured) {
            vec2 rr = clamp(rough * u_skin_lobes.xy, .035, 1.0);
            vec2 aa = clamp(sqrt(rr*rr*rr*rr + vec2(u_light_angle[i]*u_light_angle[i])), .035, 1.0);
            specTerm = mix(d_ggx(NoH, aa.x) * v_smith_joint(NoVc, NoL, aa.x),
                           d_ggx(NoH, aa.y) * v_smith_joint(NoVc, NoL, aa.y),
                           clamp(u_skin_lobes.z, 0.0, 1.0));
        }
        spec    += specTerm * F * NoL * rad * sh;
    }

    // hemisphere ambient (diffuse IBL stand-in); key shadow also dims it so contact
    // shadows read on receivers that are otherwise lifted by env light
    vec3 amb_irr = mix(u_amb_bottom, u_amb_top, N.y * 0.5 + 0.5) * u_env_intensity
                 * mix(0.45, 1.0, key_shadow);
    if (u_has_probe == 1) amb_irr = probe_diffuse(N) * u_env_intensity;
    diffuse += albedo * (vec3(1.0) - f0) * (1.0 - metal) * amb_irr * ao;
    // analytic specular IBL: blurred sky lookup along the reflection vector
    vec3 R = reflect(-V, N);
    vec3 env = env_specular(R, rough);
    vec3 indirectF0 = hair ? vec3(.025*clamp(u_hair_specular, 0.0, 1.0)) : f0;
    if (u_has_probe == 1) {
        env = (u_has_radiance == 1 ? textureLod(u_environment, probe_direction(R),
               rough * u_probe_last_mip).rgb : probe_diffuse(R)) * u_env_intensity;
        spec += env * integrated_specular(indirectF0, rough, NoVc) * ao;
    } else {
        spec += env * indirectF0 * (1.0 - .72 * rough) * mix(.35, 1.0, ao)
              * mix(.65, 1.0, key_shadow);
    }

    if (u_surface == 1 && (u_style == 0 || u_style == 6)) {
        skinLight = vec4(diffuse, 1.0 / gl_FragCoord.w);
        skinPath = vec4(u_skin_profile.rgb * u_skin_profile.a * .01,
                        clamp(skinMask * u_skin_detail.z, 0.0, 1.0));
    }

    vec3 color = diffuse + spec + emissive;

    // -----------------------------------------------------------------------
    // stylised looks
    // -----------------------------------------------------------------------
    float rim = pow(1.0 - NoV, 3.0) * u_rim_strength;

    if (u_style == 1) {
        // ---- toon: 3 hard light bands + rim + inverted-hull outline pass
        float ndl  = dot(N, normalize(u_light_dir[0]));
        float b1   = smoothstep(0.02, 0.06, ndl);
        float b2   = smoothstep(0.38, 0.42, ndl);
        float b3   = smoothstep(0.72, 0.76, ndl);
        float band = (b1 + b2 + b3) / 3.0;
        float sh   = shadow_factor(v_wpos, N, max(ndl, 0.0));
        band *= mix(0.45, 1.0, sh);
        vec3 tint  = mix(u_amb_bottom, u_light_color[0], 0.55);
        color = albedo * (0.16 + 1.15 * band) * (0.55 + 0.45 * tint);
        color += u_rim_color * rim * 0.85;
        color += emissive * 0.5;
    } else if (u_style == 2) {
        // ---- posterize: quantised colour levels + hue rotation
        float lv = max(u_posterize_levels, 2.0);
        vec3 c = color;
        // quantise in a gamma-ish domain so mid tones get real steps
        c = pow(max(c, vec3(0.0)), vec3(0.4545));
        c = floor(c * lv + 0.5) / lv;
        c = pow(c, vec3(2.2));
        c = hue_rotate(c, u_hue_shift);
        color = c;
    } else if (u_style == 3) {
        // ---- neon: dark body, electric rim, scanlines
        float ndl = max(dot(N, normalize(u_light_dir[0])), 0.0);
        float bands = 0.22 + 0.40 * smoothstep(0.05, 0.65, ndl);
        float glow = pow(1.0 - NoV, 1.5);
        color = albedo * (0.10 + 0.22 * bands) + u_style_color * 0.35;
        color += u_rim_color * glow * (1.6 + 0.9 * u_rim_strength);
        float scan = 0.5 + 0.5 * sin(v_wpos.y * 110.0 - u_time * 5.0);
        color += u_rim_color * 0.14 * scan * smoothstep(0.10, 0.85, glow);
        color += emissive;
    } else if (u_style == 4) {
        // ---- blueprint: monochrome blue + white grid + fresnel edges
        vec2 guv = v_uv * u_grid_scale;
        vec2 g = abs(fract(guv) - 0.5);
        float line = 1.0 - smoothstep(0.012, 0.04, min(g.x, g.y));
        float ndl = max(dot(N, normalize(u_light_dir[0])), 0.0);
        float fill = 0.25 + 0.55 * ndl;
        vec3 base = u_style_color * fill;
        color = base + vec3(0.55, 0.80, 1.0) * line * 0.55;
        color += vec3(0.55, 0.75, 1.0) * pow(1.0 - NoV, 3.0) * 0.45;
    } else if (u_style == 5) {
        // ---- clay: no maps, warm matte, wrapped lambert
        float ndl = max(dot(N, normalize(u_light_dir[0])), 0.0);
        float fill = 0.28 + 0.72 * (0.5 + 0.5 * ndl);
        float sh = shadow_factor(v_wpos, N, ndl);
        color = u_style_color * fill * mix(0.70, 1.0, sh);
        color += u_rim_color * pow(1.0 - NoV, 4.0) * 0.10;
    }

    // saturation trim (also makes the styles pixel-different)
    float lum = dot(color, vec3(0.2126, 0.7152, 0.0722));
    color = mix(vec3(lum), color, u_saturation);

    fragColor = vec4(max(color, vec3(0.0)), clamp(alpha, 0.0, 1.0));
}
