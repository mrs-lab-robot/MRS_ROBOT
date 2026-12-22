import { holdVideoTextures } from "./xr_profile";
import { submitVideoFrame } from "./video_diagnostics";
import {
	BackSide, CanvasTexture, Group, LinearFilter, Matrix4, Mesh, type Object3D,
	SphereGeometry, Quaternion, ShaderMaterial, SRGBColorSpace, Vector3,
	NearestFilter, TextureLoader, type Texture,
} from "three";
import { getHeadImmersiveConfig } from "./head_display_config";
import { createFisheyeUniforms, fisheyeSamplingGLSL, updateFisheyeUniforms } from "./fisheye_background";
import type { HeadDisplaySettings } from "./fisheye_config";
import type { VideoLayout } from "./video";
import { ImmersiveReference } from "./immersive_reference";

const vertexShader = `
attribute vec3 samplingDirection;
uniform float eyeCentered;
varying vec3 panoramaDirection;
void main() {
    panoramaDirection = samplingDirection;
    vec4 viewPosition = modelViewMatrix * vec4(position, 1.0);
    // Sample directions from each XR eye's origin; the SBS images already
    // contain the physical stereo baseline.
    if (eyeCentered > 0.5) viewPosition.xyz = mat3(modelViewMatrix) * position;
    gl_Position = projectionMatrix * viewPosition;
}`;

const fragmentShader = `
${fisheyeSamplingGLSL}
varying vec3 panoramaDirection;
void main() {
    gl_FragColor = sampleFisheye(panoramaDirection);
    #include <tonemapping_fragment>
    #include <colorspace_fragment>
}`;

export class ImmersiveBackground {
	private group = new Group();
	private geometry: SphereGeometry;
	private meshes: Mesh<SphereGeometry, ShaderMaterial>[] = [];
	private canvas: HTMLCanvasElement | null = null;
	private texture: CanvasTexture | null = null;
	private validityMask: Texture | null = null;
	private layout: VideoLayout = "mono";
	private lastFrameAt = -Infinity;
	private sourceTimestampUs: number | undefined;
	private wasEnabled = false;
	private needsRecenter = true;
	private position = new Vector3();
	private orientation = new Quaternion();
	private reference = new ImmersiveReference();
	private referenceValid = false;
	private localMatrix = new Matrix4();

	constructor(root: Object3D) {
		const { dome, render } = getHeadImmersiveConfig();
		const horizontal = dome.horizontalSpanDeg * Math.PI / 180;
		const vertical = dome.verticalSpanDeg * Math.PI / 180;
		this.geometry = new SphereGeometry(dome.radius, dome.widthSegments, dome.heightSegments,
			(Math.PI - horizontal) / 2, horizontal, (Math.PI - vertical) / 2, vertical);
		this.geometry.rotateY(Math.PI);
		this.geometry.setAttribute("samplingDirection", this.geometry.attributes.position.clone());
		this.group.name = "mrs-head-immersive-hemisphere-sbs";
		this.group.visible = false;
		root.add(this.group);
		for (const layer of [1, 2, 0]) {
			const material = new ShaderMaterial({ vertexShader, fragmentShader, side: BackSide,
				depthTest: true, depthWrite: false,
				uniforms: { ...createFisheyeUniforms(), clipInvalid: { value: 1 }, eyeCentered: { value: 0 } } });
			const mesh = new Mesh<SphereGeometry, ShaderMaterial>(this.geometry, material);
			mesh.name = `mrs-head-hemisphere-eye-${layer}`;
			mesh.layers.set(layer);
			mesh.renderOrder = render.renderOrder;
			mesh.pointerEvents = "none";
			mesh.frustumCulled = false;
            mesh.onBeforeRender = renderer => { if (renderer.xr.isPresenting) submitVideoFrame("main"); };
			this.group.add(mesh);
			this.meshes.push(mesh);
		}
		const config = getHeadImmersiveConfig();
		const id = config.registration.videoCalibrationId;
		if (config.calibration?.videoReady && id) {
			this.validityMask = new TextureLoader().load(
				`/api/head-immersive-validity.png?calibration_id=${encodeURIComponent(id)}`,
				texture => {
					if (this.validityMask !== texture) { texture.dispose(); return; }
					texture.minFilter = NearestFilter;
					texture.magFilter = NearestFilter;
					texture.generateMipmaps = false;
					for (const mesh of this.meshes) {
						mesh.material.uniforms.validityMask.value = texture;
						mesh.material.uniforms.hasValidityMask.value = 1;
					}
					console.info("[MRS_VR] calibrated immersive validity mask loaded");
				},
				undefined,
				() => console.warn("[MRS_VR] immersive validity mask unavailable; keeping source pixels")
			);
		}
	}

	setFrame(canvas: HTMLCanvasElement, layout: VideoLayout, sourceTimestampUs?: number) {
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
		if (!holdVideoTextures()) {
			this.texture!.needsUpdate = true;
			this.sourceTimestampUs = sourceTimestampUs;
		} else {
			// A profiling freeze is not a reliable capture-time observation.
			this.sourceTimestampUs = undefined;
		}
		this.lastFrameAt = performance.now();
	}

	clear() {
		this.lastFrameAt = -Infinity;
		this.sourceTimestampUs = undefined;
		this.group.visible = false;
	}

	get registrationWorldMatrix(): Matrix4 | undefined { return this.referenceValid ? this.reference.world : undefined; }
	get registrationVideoReady(): boolean { return this.group.visible && this.layout === "equirectangular_sbs"; }
	get registrationSourceTimestampUs(): number | undefined {
		return this.registrationVideoReady && !holdVideoTextures() ? this.sourceTimestampUs : undefined;
	}

	recenter() { this.needsRecenter = true; this.referenceValid = false; }

	update(head: Object3D, settings: HeadDisplaySettings, enabled: boolean, hidden: boolean, presenting: boolean, tracking: boolean) {
		if (enabled && !this.wasEnabled) this.recenter();
		this.wasEnabled = enabled;
		this.group.visible = false;
		this.referenceValid = false;
		if (!enabled || !tracking) return;
		// Maintain the shared reference even without a fresh or enabled video.
		const { dome, render } = getHeadImmersiveConfig();
		if (this.needsRecenter) {
			head.getWorldQuaternion(this.orientation);
			this.reference.capture(this.orientation, dome.pitchOffsetDeg, dome.yawOffsetDeg, dome.rollOffsetDeg);
			console.info("[MRS_VR] immersive-world-anchor-v2 captured");
		}
		if (dome.followHeadPosition || this.needsRecenter) {
			head.getWorldPosition(this.position);
			this.reference.updatePosition(this.position, dome.forwardOffset);
		}
		this.reference.updateWorld();
		// Convert the fixed world direction to the CURRENT entity parent, not
		// the parent pose at entry. The renderer and model use the same matrix.
		const parent = this.group.parent;
		if (!parent) return;
		parent.updateWorldMatrix(true, false);
		this.reference.toLocal(parent.matrixWorld, this.localMatrix)
			.decompose(this.group.position, this.group.quaternion, this.group.scale);
		this.needsRecenter = false;
		this.group.updateWorldMatrix(true, false);
		this.referenceValid = true;
		this.group.visible = !hidden && this.canvas !== null && (this.layout === "equirectangular_sbs" || this.layout === "mono")
			&& performance.now() - this.lastFrameAt < render.frameTimeoutMs;
		for (let i = 0; i < this.meshes.length; i++) {
			const mesh = this.meshes[i];
			mesh.visible = i === 2 ? !presenting : presenting;
			mesh.material.uniforms.eyeCentered.value = Number(presenting && dome.followHeadPosition && dome.forwardOffset === 0);
			updateFisheyeUniforms(mesh.material.uniforms, settings, i === 1,
				this.canvas ? this.canvas.width / (this.layout === "mono" ? 1 : 2) / this.canvas.height : 1,
				this.group.visible, this.layout === "equirectangular_sbs", this.layout === "mono");
		}
	}

	dispose() {
		this.texture?.dispose();
		this.validityMask?.dispose();
		this.validityMask = null;
		this.geometry.dispose();
		for (const mesh of this.meshes) mesh.material.dispose();
		this.group.removeFromParent();
	}
}
