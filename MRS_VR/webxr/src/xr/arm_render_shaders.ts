// This pass writes data, not display colors: R = URDF link ID / 255,
// G/B = camera-space surface normal (octahedral), A = coverage.
// A depth buffer keeps only the frontmost surface of the actual articulated arm.
export const detailMaskVertex = `
varying vec3 viewPosition;
void main() {
	vec4 p = modelViewMatrix * vec4(position, 1.0);
	viewPosition = p.xyz;
	gl_Position = projectionMatrix * p;
}
`;
export const detailMaskFragment = `
uniform float partId;
varying vec3 viewPosition;
void main() {
	vec3 n = normalize(cross(dFdx(viewPosition), dFdy(viewPosition)));
	if (n.z < 0.0) n = -n;
	vec2 oct = n.xy / max(abs(n.x) + abs(n.y) + abs(n.z), 0.00001);
	gl_FragColor = vec4(partId / 255.0, oct * 0.5 + 0.5, 1.0);
}
`;

export const overlayVertex = `
varying vec2 maskUV;
void main() {
	maskUV = uv;
	gl_Position = vec4(position.xy, 0.0, 1.0);
}
`;

export const overlayFragment = `
uniform sampler2D leftMask;
uniform sampler2D rightMask;
uniform vec2 leftStep;
uniform vec2 rightStep;
uniform vec2 leftPixel;
uniform vec2 rightPixel;
uniform vec2 leftTexel;
uniform vec2 rightTexel;
uniform float rightEye;
uniform bool legacy;
uniform vec3 ink;
uniform vec3 fillColor;
uniform vec3 rightInk;
uniform vec3 jointInk;
uniform vec3 rightJointInk;
uniform vec3 rightFillColor;
uniform vec3 haloInk;
uniform float contourOpacity;
uniform float fillOpacity;
uniform float outerWidth;
uniform float seamWidth;
uniform float seamOpacity;
uniform float creaseWidth;
uniform float creaseOpacity;
uniform float majorCreaseSupport;
uniform int requiredSupportPairs;
uniform bool useRawEdges;
uniform sampler2D leftRawEdges;
uniform sampler2D rightRawEdges;
uniform bool suppressGripperCreases;
uniform float shading;
uniform float haloWidth;
uniform float haloOpacity;
uniform float bandWidth;
uniform float bandOpacity;
varying vec2 maskUV;

vec4 readMask(vec2 uv, bool right) {
	return right ? texture2D(rightMask, uv) : texture2D(leftMask, uv);
}

// Never interpolate link IDs or encoded normals across boundaries.
vec4 readPart(vec2 uv, bool right, vec2 texel) {
	vec2 center = (floor(uv / texel) + 0.5) * texel;
	return readMask(clamp(center, texel * 0.5, 1.0 - texel * 0.5), right);
}
float idOf(vec4 p) { return floor(p.r * 255.0 + 0.5); }
vec3 normalOf(vec4 p) {
	vec2 f = p.gb * 2.0 - 1.0;
	return normalize(vec3(f, max(0.0, 1.0 - abs(f.x) - abs(f.y))));
}
float coverage(float a) { return smoothstep(0.12, 0.75, a); }
float unionAround(vec2 uv, bool right, vec2 stepUV, vec2 texel, inout float owner) {
	float expanded = 0.0;
	for (int i = 0; i < 8; ++i) {
		float angle = float(i) * 0.78539816339;
		vec2 at = uv + vec2(cos(angle), sin(angle)) * stepUV;
		float a = coverage(readMask(at, right).a);
		if (a > expanded) {
			expanded = a;
			float id = idOf(readPart(at, right, texel));
			if (id > 0.0) owner = id;
		}
	}
	return expanded;
}

// Compare only the front visible surfaces. A link boundary is not a crease,
// and background samples are not internal lines.
float seamAt(vec4 center, vec4 adjacent) {
	return idOf(adjacent) > 0.0 && idOf(adjacent) != idOf(center) ? 1.0 : 0.0;
}
float creaseAt(vec4 center, vec4 adjacent) {
	if (idOf(adjacent) != idOf(center)) return 0.0;
	return 1.0 - smoothstep(0.60, 0.74, dot(normalOf(center), normalOf(adjacent)));
}
float lineAt(vec2 uv, bool right, vec2 offset, vec2 texel, vec4 p, bool crease) {
	vec4 east = readPart(uv + vec2(offset.x, 0.0), right, texel);
	vec4 west = readPart(uv - vec2(offset.x, 0.0), right, texel);
	vec4 north = readPart(uv + vec2(0.0, offset.y), right, texel);
	vec4 south = readPart(uv - vec2(0.0, offset.y), right, texel);
	if (crease) return max(max(creaseAt(p, east), creaseAt(p, west)), max(creaseAt(p, north), creaseAt(p, south)));
	return max(max(seamAt(p, east), seamAt(p, west)), max(seamAt(p, north), seamAt(p, south)));
}
// R12: preserve strong, spatially supported visible shell edges, not every
// triangle edge. Require broad, consistent surface normals on both sides
// and along the tangent; small grooves, fasteners and isolated facets fail.
float majorCreaseAt(vec2 uv, bool right, vec2 stepUV, vec2 supportUV, vec2 texel, vec4 p) {
	vec4 q = readPart(uv + stepUV, right, texel);
	float part = idOf(p);
	if (idOf(q) != part) return 0.0;
	vec3 n0 = normalOf(p);
	vec3 n1 = normalOf(q);
	// Starting from the original 35-degree structural-angle criterion.
	float edge = 1.0 - smoothstep(0.72, 0.819152, dot(n0, n1));
	if (edge < 0.02) return 0.0;
	if (requiredSupportPairs == 0) return edge;
	vec2 spread = sign(stepUV) * supportUV;
	vec2 along = abs(stepUV.x) > 0.0 ? vec2(0.0, supportUV.y) : vec2(supportUV.x, 0.0);
	int validPairs = 0;
	for (int i = -1; i <= 1; ++i) {
		vec2 tangent = float(i) * along;
		vec4 a = readPart(uv - spread + tangent, right, texel);
		vec4 b = readPart(uv + stepUV + spread + tangent, right, texel);
		if (idOf(a) != part || idOf(b) != part) {
			if (requiredSupportPairs == 3) return 0.0;
			continue;
		}
		vec3 na = normalOf(a);
		vec3 nb = normalOf(b);
		if (dot(n0, na) >= 0.88 && dot(n1, nb) >= 0.88 && dot(na, nb) <= 0.819152) validPairs++;
		else if (requiredSupportPairs == 3) return 0.0;
	}
	return validPairs >= requiredSupportPairs ? edge : 0.0;
}
float majorCreaseLine(vec2 uv, bool right, vec2 offset, vec2 supportUV, vec2 texel, vec4 p) {
	float e = majorCreaseAt(uv, right, vec2(offset.x, 0.0), supportUV, texel, p);
	float w = majorCreaseAt(uv, right, vec2(-offset.x, 0.0), supportUV, texel, p);
	float n = majorCreaseAt(uv, right, vec2(0.0, offset.y), supportUV, texel, p);
	float s = majorCreaseAt(uv, right, vec2(0.0, -offset.y), supportUV, texel, p);
	return max(max(e, w), max(n, s));
}
void over(inout vec3 rgb, inout float a, vec3 color, float opacity) {
	rgb = color * opacity + rgb * (1.0 - opacity);
	a = opacity + a * (1.0 - opacity);
}

void main() {
#ifdef VIEW_ID
	bool right = int(VIEW_ID) == 1;
#else
	bool right = rightEye > 0.5;
#endif
	vec2 stepUV = right ? rightStep : leftStep;
	// R00 retains the previous exact white-union mask and compositing path.
	if (legacy) {
		vec2 diagonal = stepUV * 0.70710678;
		float body = readMask(maskUV, right).r;
		float expanded = max(readMask(maskUV + vec2(stepUV.x, 0.0), right).r,
		                     readMask(maskUV - vec2(stepUV.x, 0.0), right).r);
		expanded = max(expanded, readMask(maskUV + vec2(0.0, stepUV.y), right).r);
		expanded = max(expanded, readMask(maskUV - vec2(0.0, stepUV.y), right).r);
		expanded = max(expanded, readMask(maskUV + diagonal, right).r);
		expanded = max(expanded, readMask(maskUV - diagonal, right).r);
		expanded = max(expanded, readMask(maskUV + vec2(diagonal.x, -diagonal.y), right).r);
		expanded = max(expanded, readMask(maskUV + vec2(-diagonal.x, diagonal.y), right).r);
		float inside = coverage(body);
		float contour = max(coverage(expanded) - inside, 0.0) * contourOpacity;
		float fill = inside * fillOpacity * (1.0 - contour);
		float alpha = contour + fill;
		if (alpha < 0.01) discard;
		gl_FragColor = vec4((ink * contour + fillColor * fill) / alpha, alpha);
	} else {
		vec2 pixel = right ? rightPixel : leftPixel;
		vec2 texel = right ? rightTexel : leftTexel;
		float inside = coverage(readMask(maskUV, right).a);
		vec4 p = readPart(maskUV, right, texel);
		float part = idOf(p);
		float owner = part;
		vec3 rgb = vec3(0.0);
		float alpha = 0.0;
		// Outside (and subpixel edge) only: draw the full-arm silhouette.
		float outer = 0.0;
		float halo = 0.0;
		if (inside < 0.999) {
			outer = max(unionAround(maskUV, right, pixel * outerWidth, texel, owner) - inside, 0.0);
			if (haloWidth > 0.0) {
				float haloOwner = owner;
				halo = max(unionAround(maskUV, right, pixel * (outerWidth + haloWidth), texel, haloOwner) - inside, 0.0);
			}
		}
		if (inside <= 0.0 && outer <= 0.0 && halo <= 0.0) discard;
		bool rightArm = (part > 0.0 ? part : owner) >= 17.0;
		vec3 lineColor = rightArm ? rightInk : ink;
		vec3 jointLineColor = rightArm ? rightJointInk : jointInk;
		vec3 surfaceColor = (part > 0.0 ? part : owner) >= 17.0 ? rightFillColor : fillColor;
		if (inside > 0.0) {
			float a = fillOpacity;
			float seam = 0.0;
			float crease = 0.0;
			float light = 0.7;
			if (part > 0.0) {
				light = clamp(0.45 + 0.55 * dot(normalOf(p), vec3(-0.35, 0.63, 0.69)), 0.0, 1.0);
				// One mask texel is the minimum useful sampling distance;
				// attenuate thin lines rather than letting their samples vanish.
				if (seamWidth > 0.0) {
					vec2 requested = pixel * seamWidth * 0.5;
					float strength = min(1.0, max(requested.x / texel.x, requested.y / texel.y));
					seam = lineAt(maskUV, right, max(requested, texel), texel, p, false) * strength;
				}
				// Keep the real gripper mesh and its link boundaries, but omit
				// internal fin/groove lines when the style requests it.
				float localPart = part >= 17.0 ? part - 16.0 : part;
				if (creaseWidth > 0.0 && seam < 0.01 && !(suppressGripperCreases && localPart >= 8.0)) {
					vec2 requested = pixel * creaseWidth * 0.5;
					float strength = min(1.0, max(requested.x / texel.x, requested.y / texel.y));
					vec2 offset = max(requested, texel);
					crease = majorCreaseSupport > 0.0
						? majorCreaseLine(maskUV, right, offset, max(pixel * majorCreaseSupport, texel), texel, p) * strength
						: lineAt(maskUV, right, offset, texel, p, true) * strength;
					if (useRawEdges) {
						float raw = right ? texture2D(rightRawEdges, maskUV).r : texture2D(leftRawEdges, maskUV).r;
						crease = max(crease, raw);
					}
				}
				if (bandWidth > 0.0) {
					a += bandOpacity * lineAt(maskUV, right, max(pixel * bandWidth, texel), texel, p, false);
				}
			}
			over(rgb, alpha, surfaceColor * (1.0 - shading * 0.50 + shading * 0.70 * light), inside * a);
			over(rgb, alpha, lineColor, inside * crease * creaseOpacity);
			over(rgb, alpha, jointLineColor, inside * seam * seamOpacity);
		}
		over(rgb, alpha, haloInk, halo * haloOpacity);
		over(rgb, alpha, lineColor, outer * contourOpacity);
		if (alpha < 0.01) discard;
		gl_FragColor = vec4(rgb / alpha, alpha);
	}
	#include <colorspace_fragment>
}
`;

// One instanced screen-space quad per original 35-degree mesh edge. Its
// coverage is combined with the visible crease mask, not drawn over the scene.
export const rawEdgeVertex = `
attribute vec3 segmentStart;
attribute vec3 segmentEnd;
uniform vec2 targetSize;
uniform float lineWidth;
varying vec2 lineCoord;
varying float lineLength;
varying vec2 inverseDepth;
void main() {
	vec3 a = (modelViewMatrix * vec4(segmentStart, 1.0)).xyz;
	vec3 b = (modelViewMatrix * vec4(segmentEnd, 1.0)).xyz;
	// Clip in camera space before dividing by w (perspective XR projection).
	float nearDepth = projectionMatrix[3][2] / (projectionMatrix[2][2] - 1.0);
	float da = -a.z;
	float db = -b.z;
	if (max(da, db) <= nearDepth) {
		gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
		lineCoord = vec2(0.0); lineLength = 0.0; inverseDepth = vec2(1.0);
		return;
	}
	if (da < nearDepth) a = mix(a, b, (nearDepth - da) / (db - da));
	if (db < nearDepth) b = mix(b, a, (nearDepth - db) / (-a.z - db));
	vec4 ca = projectionMatrix * vec4(a, 1.0);
	vec4 cb = projectionMatrix * vec4(b, 1.0);
	vec2 pa = ca.xy / ca.w * targetSize * 0.5;
	vec2 pb = cb.xy / cb.w * targetSize * 0.5;
	vec2 delta = pb - pa;
	float len = length(delta);
	vec2 axis = len > 0.00001 ? delta / len : vec2(1.0, 0.0);
	vec2 normal = vec2(-axis.y, axis.x);
	float extent = lineWidth * 0.5 + 0.5;
	float along = position.x * len + (2.0 * position.x - 1.0) * extent;
	float across = position.y * extent;
	vec2 px = pa + along * axis + across * normal;
	gl_Position = vec4(px * 2.0 / targetSize, 0.0, 1.0);
	lineCoord = vec2(along, across);
	lineLength = len;
	inverseDepth = vec2(1.0 / -a.z, 1.0 / -b.z);
}
`;
export const rawEdgeFragment = `
uniform highp sampler2D surfaceDepth;
uniform vec2 targetSize;
uniform vec2 depthCoefficients;
uniform float lineWidth;
uniform float maxBehind;
varying vec2 lineCoord;
varying float lineLength;
varying vec2 inverseDepth;
void main() {
	float along = clamp(lineCoord.x, 0.0, lineLength);
	float d = length(vec2(lineCoord.x - along, lineCoord.y));
	float a = clamp(lineWidth * 0.5 + 0.5 - d, 0.0, 1.0);
	if (a <= 0.0) discard;
	if (maxBehind >= 0.0) {
		float t = along / max(lineLength, 0.00001);
		float edgeDepth = 1.0 / mix(inverseDepth.x, inverseDepth.y, t);
		float z = texture2D(surfaceDepth, gl_FragCoord.xy / targetSize).r;
		float frontDepth = depthCoefficients.y / (2.0 * z - 1.0 + depthCoefficients.x);
		if (edgeDepth > frontDepth + maxBehind) discard;
	}
	gl_FragColor = vec4(a);
}
`;
