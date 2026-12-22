import { holdVideoTextures } from "./xr_profile";
import { submitVideoFrame } from "./video_diagnostics";
import {
	CanvasTexture, Group, LinearFilter, Mesh, MeshBasicMaterial,
	type Object3D, ShaderMaterial, PlaneGeometry, SRGBColorSpace, Vector2,
} from "three";
import type { HeadDisplaySettings } from "./fisheye_config";
import type { VideoLayout } from "./video";
import { headWindowDimensions } from "./head_window";
import { getHeadDisplayConfig, getHeadImmersiveConfig } from "./head_display_config";

function windowGeometry(width: number, height: number) {
	return new PlaneGeometry(width, height);
}

const vertexShader = `
varying vec2 panelUv;
void main() {
    panelUv = uv;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
}`;

export const fisheyeSamplingGLSL = `
uniform sampler2D video;
uniform vec2 center;
uniform vec2 imageRadius;
uniform float halfFov;
uniform float equisolid;
uniform float eyeOffset;
uniform float flipY;
uniform float freshFrame;
uniform float preprojected;
uniform float monoFrame;
uniform vec2 monoTangent;
uniform vec2 sourceFov;
uniform float clipInvalid;
uniform sampler2D validityMask;
uniform float hasValidityMask;
vec4 missingRay() {
    if (clipInvalid > 0.5) discard;
    return vec4(0.0, 0.0, 0.0, 1.0);
}
vec4 sampleFisheye(vec3 viewDirection) {
    if (freshFrame < 0.5) {
        return missingRay();
    }
    vec3 ray = normalize(viewDirection);
    if (monoFrame > 0.5) {
        if (ray.z >= 0.0) return missingRay();
        vec2 uv = ray.xy / -ray.z / monoTangent * 0.5 + 0.5;
        if (any(lessThan(uv, vec2(0.0))) || any(greaterThan(uv, vec2(1.0))))
            return missingRay();
        return texture2D(video, uv);
    }
    if (preprojected > 0.5) {
        vec2 uv = vec2(atan(ray.x, -ray.z),
            asin(clamp(ray.y, -1.0, 1.0))) / sourceFov + 0.5;
        if (any(lessThan(uv, vec2(0.0))) || any(greaterThan(uv, vec2(1.0))))
            return missingRay();
        vec2 texel = vec2(1.0 / float(textureSize(video, 0).x), 0.5 / float(textureSize(video, 0).y));
        uv = clamp(uv, texel, vec2(1.0) - texel);
        vec2 sbsUv = vec2(uv.x * 0.5 + eyeOffset, uv.y);
        if (clipInvalid > 0.5 && hasValidityMask > 0.5 &&
            texture2D(validityMask, sbsUv).r < 0.5) discard;
        return texture2D(video, sbsUv);
    }
    float transverse = length(ray.xy);
    float theta = atan(transverse, -ray.z);
    if (theta > halfFov) {
        return missingRay();
    } else {
        float radial = equisolid > 0.5
            ? sin(theta * 0.5) / sin(halfFov * 0.5)
            : theta / halfFov;
        vec2 direction = transverse > 0.000001 ? ray.xy / transverse : vec2(0.0);
        direction.y *= flipY;
        vec2 uv = center + direction * radial * imageRadius;
        if (any(lessThan(uv, vec2(0.0))) || any(greaterThan(uv, vec2(1.0)))) {
            return missingRay();
        } else {
            // Keep filtering within the chosen eye, including at the SBS seam.
            vec2 texel = vec2(1.0 / float(textureSize(video, 0).x), 0.5 / float(textureSize(video, 0).y));
            uv = clamp(uv, texel, vec2(1.0) - texel);
            return texture2D(video, vec2(uv.x * 0.5 + eyeOffset, uv.y));
        }
    }
}`;

const fragmentShader = `
${fisheyeSamplingGLSL}
uniform float panelAspect;
uniform float perspectiveTangent;
varying vec2 panelUv;
void main() {
    // One pinhole focal scale for both axes, then query the source direction.
    vec2 plane = (panelUv - 0.5) * 2.0 * perspectiveTangent;
    gl_FragColor = sampleFisheye(vec3(plane.x, plane.y / panelAspect, -1.0));
    #include <tonemapping_fragment>
    #include <colorspace_fragment>
}`;

export function createFisheyeUniforms() {
	return {
		video: { value: null as CanvasTexture | null }, center: { value: new Vector2() },
		imageRadius: { value: new Vector2() }, halfFov: { value: 1 },
		equisolid: { value: 0 }, eyeOffset: { value: 0 }, flipY: { value: 1 },
		freshFrame: { value: 0 }, preprojected: { value: 0 },
		monoFrame: { value: 0 }, monoTangent: { value: new Vector2() },
		sourceFov: { value: new Vector2() },
		clipInvalid: { value: 0 }, validityMask: { value: null }, hasValidityMask: { value: 0 },
	};
}

export function updateFisheyeUniforms(
	u: ShaderMaterial["uniforms"], settings: HeadDisplaySettings,
	rightEye: boolean, aspect: number, fresh: boolean, preprojected = false, mono = false,
) {
	const eye = rightEye ? settings.right : settings.left;
	u.center.value.set(eye.centerX, 1 - eye.centerY);
	u.imageRadius.value.set(eye.radius, eye.radius * aspect * eye.verticalScale);
	u.halfFov.value = settings.fovDeg * Math.PI / 360;
	u.equisolid.value = Number(settings.projection === "equisolid");
	u.eyeOffset.value = (preprojected ? rightEye : rightEye !== settings.swapEyes) ? 0.5 : 0;
	u.flipY.value = settings.flipY ? -1 : 1;
	u.freshFrame.value = Number(fresh);
	u.preprojected.value = Number(preprojected);
	u.monoFrame.value = Number(mono);
	const tangent = Math.tan(getHeadImmersiveConfig().perspectiveScreen.horizontalFovDeg * Math.PI / 360);
	u.monoTangent.value.set(tangent, tangent / aspect);
	const source = getHeadDisplayConfig().source;
	u.sourceFov.value.set(source.horizontalFovDeg * Math.PI / 180, source.verticalFovDeg * Math.PI / 180);
}

export class FisheyeBackground {
	private group = new Group();
	private geometry = windowGeometry(headWindowDimensions().width, headWindowDimensions().height);
	private meshes: Mesh<PlaneGeometry, ShaderMaterial>[] = [];
	private frame = new Mesh(windowGeometry(headWindowDimensions().width + 0.024, headWindowDimensions().height + 0.024), new MeshBasicMaterial({ color: 0x27323a }));
	private canvas: HTMLCanvasElement | null = null;
	private texture: CanvasTexture | null = null;
	private layout: VideoLayout = "mono";
	private lastFrameAt = -Infinity;
	private width = headWindowDimensions().width;
	private aspect = 16 / 9;

	constructor(root: Object3D) {
		this.group.name = "mrs-head-browser-window-stereo-autofit";
		this.group.visible = false;
		root.add(this.group);
		this.frame.layers.enable(1);
		this.frame.layers.enable(2);
		this.frame.pointerEvents = "none";
		this.frame.position.z = -0.006;
		this.group.add(this.frame);
		for (const layer of [1, 2, 0]) {
			const material = new ShaderMaterial({ vertexShader, fragmentShader,
				uniforms: { ...createFisheyeUniforms(), panelAspect: { value: this.aspect }, perspectiveTangent: { value: 1 } } });
			const mesh = new Mesh(this.geometry, material);
			mesh.name = `mrs-head-window-eye-${layer}`;
			mesh.layers.set(layer);
			mesh.pointerEvents = "none";
			mesh.frustumCulled = false;
            mesh.onBeforeRender = renderer => { if (renderer.xr.isPresenting) submitVideoFrame("main"); };
			this.group.add(mesh);
			this.meshes.push(mesh);
		}
	}

	setFrame(canvas: HTMLCanvasElement, layout: VideoLayout) {
		if (this.canvas !== canvas) {
			this.texture?.dispose();
			this.canvas = canvas;
			this.texture = new CanvasTexture(canvas);
			this.texture.colorSpace = SRGBColorSpace;
			this.texture.minFilter = LinearFilter;
			this.texture.magFilter = LinearFilter;
			this.texture.generateMipmaps = false;
			for (const mesh of this.meshes) mesh.material.uniforms.video.value = this.texture;
		}
		this.layout = layout;
		if (!holdVideoTextures()) this.texture!.needsUpdate = true;
		this.lastFrameAt = performance.now();
	}

	clear() {
		this.lastFrameAt = -Infinity;
		this.group.visible = false;
	}

	update(settings: HeadDisplaySettings, hidden: boolean, presenting: boolean) {
		this.group.visible = !hidden;
		if (hidden) return false;
		const dimensions = headWindowDimensions();
		if (this.width !== dimensions.width || this.aspect !== dimensions.aspect) {
			this.width = dimensions.width;
			this.aspect = dimensions.aspect;
			this.geometry.dispose();
			this.geometry = windowGeometry(dimensions.width, dimensions.height);
			this.frame.geometry.dispose();
			this.frame.geometry = windowGeometry(dimensions.width + 0.024, dimensions.height + 0.024);
			for (const mesh of this.meshes) mesh.geometry = this.geometry;
		}
		// The workspace anchors the whole layout, including the head window.
		this.frame.position.set(0, dimensions.offsetY, -0.006);
		const sourceAspect = this.canvas ? this.canvas.width / (this.layout === "mono" ? 1 : 2) / this.canvas.height : 1;
		const fresh = this.canvas !== null && performance.now() - this.lastFrameAt < dimensions.frameTimeoutMs;
		const perspectiveTangent = Math.tan(
			getHeadImmersiveConfig().perspectiveScreen.horizontalFovDeg * Math.PI / 360);

		for (let i = 0; i < this.meshes.length; i++) {
			const mesh = this.meshes[i];
			mesh.position.set(0, dimensions.offsetY, 0);
			mesh.visible = i === 2 ? !presenting : presenting;
			mesh.material.uniforms.panelAspect.value = this.aspect;
			mesh.material.uniforms.perspectiveTangent.value = perspectiveTangent;
			updateFisheyeUniforms(mesh.material.uniforms, settings, i === 1, sourceAspect, fresh,
				this.layout === "equirectangular_sbs", this.layout === "mono");
		}
		return true;
	}

	dispose() {
		this.texture?.dispose();
		this.geometry.dispose();
		this.frame.geometry.dispose();
		this.frame.material.dispose();
		for (const mesh of this.meshes) mesh.material.dispose();
		this.group.removeFromParent();
	}
}
