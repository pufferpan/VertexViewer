#version 330 core
// Post-process: exposure -> optional bloom -> ACES -> sRGB -> vignette -> grain
in vec2 v_uv;
out vec4 fragColor;

uniform sampler2D u_scene;
uniform int u_background_mode;
uniform vec3 u_background_color;
uniform vec2 u_background_scale;
uniform sampler2D u_background_image;
uniform vec2  u_texel;
uniform float u_exposure;     // 2^EV
uniform float u_bloom;
uniform float u_vignette;
uniform float u_grain;
uniform float u_saturation;
uniform float u_contrast;     // 1.0 = 原样；>1 压对比
uniform float u_ca;           // 色散强度（画面边缘那点红/蓝分离）
uniform float u_time;
uniform vec3 u_event_glitch;   // block offset, RGB offset, time scale
uniform float u_event_seconds;
uniform int u_diffuse_skin;
uniform sampler2D u_skin_light, u_skin_mfp;
uniform float u_focal_pixels;

// A short, depth-aware screen-space integration of the normalized diffusion
// profile. Per-channel mean free paths are in metres, as is camera-space Z.
vec3 skin_diffusion()
{
    vec4 profile = texture(u_skin_mfp, v_uv);
    vec4 center = texture(u_skin_light, v_uv);
    float span = max(max(profile.x, profile.y), profile.z);
    if (profile.a <= 0.0 || span <= 0.0 || center.a <= 0.0) return vec3(0);
    float pixelsPerMeter = u_focal_pixels / center.a;
    if (span * pixelsPerMeter < .25) return vec3(0);
    vec3 distanceScale = max(profile.rgb, vec3(.00001));
    vec3 sum = vec3(0), total = vec3(0);
    // Midpoint rings use the integral of r * Burley's radial profile.
    for (int ring = 0; ring < 3; ++ring) {
        float inner = ring == 0 ? 0.0 : (ring == 1 ? .4 : 1.5);
        float outer = ring == 0 ? .4 : (ring == 1 ? 1.5 : 4.0);
        float radius = .5 * (inner + outer) * span;
        vec3 lo = inner * span / distanceScale, hi = outer * span / distanceScale;
        vec3 weight = .25 * (exp(-lo)-exp(-hi)) + .75 * (exp(-lo/3.0)-exp(-hi/3.0));
        for (int tap = 0; tap < 6; ++tap) {
            float angle = (float(tap) + .5*float(ring))*1.04719755;
            vec2 uv = v_uv + vec2(cos(angle),sin(angle)) * radius * pixelsPerMeter * u_texel;
            vec4 sampleLight = texture(u_skin_light, uv);
            vec4 neighbor = texture(u_skin_mfp, uv);
            float valid = step(.001, neighbor.a) * exp(-abs(sampleLight.a-center.a)/max(radius,.0001));
            // Narrow channels whose kernel is subpixel keep the center sample.
            vec3 blend = smoothstep(vec3(.25), vec3(1), distanceScale*pixelsPerMeter)
                       * min(vec3(1), distanceScale/max(radius*.5,.00001));
            sum += (sampleLight.rgb-center.rgb)*weight*valid*blend;
            total += weight;
        }
    }
    return profile.a * sum / max(total, vec3(.0001));
}

vec3 aces_fit(vec3 x)
{
    const float a = 2.51, b = 0.03, c = 2.43, d = 0.59, e = 0.14;
    return clamp((x * (a * x + b)) / (x * (c * x + d) + e), 0.0, 1.0);
}

vec3 to_srgb(vec3 c)
{
    c = max(c, vec3(0.0));
    return mix(c * 12.92, 1.055 * pow(c, vec3(1.0 / 2.4)) - 0.055,
               step(vec3(0.0031308), c));
}

float hash12(vec2 p)
{
    return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453);
}

void main()
{
    vec3 background = u_background_color;
    if (u_background_mode == 2) {
        vec2 uv = (v_uv - .5) * u_background_scale + .5;
        vec4 image = texture(u_background_image, uv);  // premultiplied display RGB
        background = image.rgb + (1.0 - image.a) * background;
    } else if (u_background_mode == 3) {
        vec2 grid = mod(floor(vec2(v_uv.x, 1.0-v_uv.y) / u_texel), 32.0);
        if (min(grid.x, grid.y) < 1.0) background = vec3(58, 58, 64) / 255.0;
    }
    vec4 scene = texture(u_scene, v_uv);
    float coverage = scene.a;
    // 一点点径向色散：越靠边越明显，看着更「镜头」
    vec2 dvec = v_uv - 0.5;
    float rad = dot(dvec, dvec);
    float ca = u_ca * rad * 6.0;
    vec3 c;
    if (ca > 0.00001) {
        vec4 red = texture(u_scene, v_uv + dvec * ca);
        vec4 blue = texture(u_scene, v_uv - dvec * ca);
        c = vec3(red.r, scene.g, blue.b);
        coverage = max(coverage, max(red.a, blue.a));
        c *= u_exposure;
    } else {
        c = scene.rgb * u_exposure;
    }

    if (u_bloom > 0.0) {
        vec3 b = vec3(0.0);
        float wsum = 0.0;
        for (int i = 0; i < 8; ++i) {
            float ang = float(i) * 0.7853982;
            vec2 dir = vec2(cos(ang), sin(ang));
            for (int r = 1; r <= 3; ++r) {
                vec3 s = texture(u_scene, v_uv + dir * u_texel * float(r) * 5.0).rgb * u_exposure;
                float w = 1.0 / float(r);
                b += max(s - 0.75, vec3(0.0)) * w;
                wsum += w;
            }
        }
        vec3 glow = b / wsum * u_bloom;
        c += glow;
        coverage += (1.0 - coverage) * clamp(max(glow.r, max(glow.g, glow.b)), 0.0, 1.0);
    }
    if (u_event_glitch.x > 0.0 || u_event_glitch.y > 0.0) {
        float step_time = floor(u_event_seconds * u_event_glitch.z);
        float strip = hash12(vec2(floor(v_uv.y * 25.0), step_time));
        float offset = (strip - .5) * u_event_glitch.x * step(.58, strip);
        float split = u_event_glitch.y * step(.6, strip);
        vec2 uv = clamp(v_uv + vec2(offset, 0), 0.0, 1.0);
        vec4 red = texture(u_scene, uv + vec2(split, 0));
        vec4 green = texture(u_scene, uv);
        vec4 blue = texture(u_scene, uv - vec2(split, 0));
        float amount = step(.58, strip) * .8;
        c = mix(c, vec3(red.r, green.g, blue.b) * u_exposure, amount);
        coverage = mix(coverage, max(red.a, max(green.a, blue.a)), amount);
    }

    if (u_diffuse_skin != 0) c = max(c + skin_diffusion()*u_exposure, vec3(0));
    if (u_background_mode != 0) {
        if (coverage <= 0.0) {
            fragColor = vec4(background, 1.0);
            return;
        }
        c /= coverage;  // grade the foreground before compositing in display space
    }
    c = aces_fit(c);
    float lum = dot(c, vec3(0.2126, 0.7152, 0.0722));
    c = mix(vec3(lum), c, u_saturation);
    c = to_srgb(c);
    // 对比：放到感知空间（sRGB 之后）再做，暗部不会被压成一团黑
    if (abs(u_contrast - 1.0) > 0.001) {
        c = clamp((c - 0.5) * u_contrast + 0.5, 0.0, 1.0);
    }

    vec2 p = v_uv * 2.0 - 1.0;
    c *= 1.0 - u_vignette * dot(p, p) * 0.45;
    c += (hash12(v_uv * vec2(1920.0, 1080.0) + u_time) - 0.5) * u_grain;

    c = clamp(c, 0.0, 1.0);
    if (u_background_mode != 0) c = mix(background, c, coverage);
    fragColor = vec4(c, 1.0);
}
