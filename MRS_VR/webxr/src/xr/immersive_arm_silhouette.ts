import {
	ArrayCamera, Camera, Color, Mesh, MeshBasicMaterial, PlaneGeometry, Scene,
	ShaderMaterial, Vector2, WebGLRenderTarget, type Object3D, type WebGLRenderer,
} from "three";

const MASK_LIMIT = 720;
const CONTOUR_WIDTH = 4;
const CONTOUR_OPACITY = 0.92;
const FILL_OPACITY = 0.10;

const vertexShader = `
varying vec2 maskUV;
void main() {
	maskUV = uv;
	gl_Position = vec4(position.xy, 0.0, 1.0);
}`;

const fragmentShader = `
uniform sampler2D leftMask;
uniform sampler2D rightMask;
uniform vec2 leftStep;
uniform vec2 rightStep;
uniform float rightEye;
uniform vec3 ink;
uniform vec3 fillColor;
uniform float contourOpacity;
uniform float fillOpacity;
varying vec2 maskUV;

float sampleMask(vec2 uv, bool right) {
	return right ? texture2D(rightMask, uv).r : texture2D(leftMask, uv).r;
}

void main() {
#ifdef VIEW_ID
	bool right = int(VIEW_ID) == 1;
#else
	bool right = rightEye > 0.5;
#endif
	vec2 stepUV = right ? rightStep : leftStep;
	vec2 diagonal = stepUV * 0.70710678;
	float body = sampleMask(maskUV, right);
	float expanded = max(sampleMask(maskUV + vec2(stepUV.x, 0.0), right),
	                     sampleMask(maskUV - vec2(stepUV.x, 0.0), right));
	expanded = max(expanded, sampleMask(maskUV + vec2(0.0, stepUV.y), right));
	expanded = max(expanded, sampleMask(maskUV - vec2(0.0, stepUV.y), right));
	expanded = max(expanded, sampleMask(maskUV + diagonal, right));
	expanded = max(expanded, sampleMask(maskUV - diagonal, right));
	expanded = max(expanded, sampleMask(maskUV + vec2(diagonal.x, -diagonal.y), right));
	expanded = max(expanded, sampleMask(maskUV + vec2(-diagonal.x, diagonal.y), right));
	float inside = smoothstep(0.12, 0.75, body);
	float contour = max(smoothstep(0.12, 0.75, expanded) - inside, 0.0) * contourOpacity;
	float fill = inside * fillOpacity * (1.0 - contour);
	float alpha = contour + fill;
	if (alpha < 0.01) discard;
	gl_FragColor = vec4((ink * contour + fillColor * fill) / alpha, alpha);
	#include <colorspace_fragment>
}`;

/** Contour of the combined arm silhouette, evaluated separately for each eye. */
export class ImmersiveArmSilhouette {
	private readonly maskScene = new Scene();
	private readonly maskCamera = new Camera();
	private readonly maskMaterial = new MeshBasicMaterial({ color: 0xffffff, toneMapped: false, depthTest: false, depthWrite: false });
	private readonly targets = [0, 1].map(() => new WebGLRenderTarget(1, 1, {
		depthBuffer: false, stencilBuffer: false,
	}));
	private readonly material = new ShaderMaterial({
		vertexShader, fragmentShader, transparent: true, toneMapped: false,
		depthTest: false, depthWrite: false,
		uniforms: {
			leftMask: { value: this.targets[0].texture },
			rightMask: { value: this.targets[1].texture },
			leftStep: { value: new Vector2() },
			rightStep: { value: new Vector2() },
			rightEye: { value: 0 },
			ink: { value: new Color(0x293031) },
			fillColor: { value: new Color(0xd3d5d3) },
			contourOpacity: { value: CONTOUR_OPACITY },
			fillOpacity: { value: FILL_OPACITY },
		},
	});
	private readonly overlay = new Mesh(new PlaneGeometry(2, 2), this.material);
	private readonly pairs: { source: Mesh; mask: Mesh }[] = [];
	private readonly previousRender: Scene["onBeforeRender"];
	private readonly beforeRender: Scene["onBeforeRender"];
	private readonly clearColor = new Color();
	private rightCamera: Camera | undefined;
	private failed = false;

	constructor(
		private readonly scene: Scene,
		private readonly root: Object3D,
		private readonly armSurface: MeshBasicMaterial,
	) {
		this.maskCamera.matrixAutoUpdate = false;
		root.traverse(node => {
			if (!(node instanceof Mesh) || node.material !== armSurface) return;
			const mask = new Mesh(node.geometry, this.maskMaterial);
			mask.matrixAutoUpdate = false;
			this.maskScene.add(mask);
			this.pairs.push({ source: node, mask });
		});
		this.overlay.name = "immersive-arm-silhouette";
		this.overlay.visible = false;
		this.overlay.frustumCulled = false;
		this.overlay.pointerEvents = "none";
		this.overlay.renderOrder = 21;
		this.overlay.onBeforeRender = (_renderer, _scene, camera) => {
			this.material.uniforms.rightEye.value = Number(camera === this.rightCamera);
			this.material.uniformsNeedUpdate = true;
		};
		scene.add(this.overlay);
		this.previousRender = scene.onBeforeRender;
		this.beforeRender = (...args) => {
			this.previousRender.apply(scene, args);
			const [renderer, , camera] = args;
			this.prepare(renderer, camera);
		};
		scene.onBeforeRender = this.beforeRender;
	}

	private prepare(renderer: WebGLRenderer, camera: Camera) {
		this.overlay.visible = false;
		this.armSurface.visible = true;
		if (this.failed || !renderer.xr.isPresenting || !this.root.visible || !(camera instanceof ArrayCamera) || camera.cameras.length !== 2) return;
		const [left, right] = camera.cameras;
		if (!left.viewport?.z || !left.viewport?.w || !right.viewport?.z || !right.viewport?.w) return;
		this.rightCamera = right;

		// Draw the masks in normal single-camera passes, then restore the XR
		// framebuffer before the main renderer starts collecting draw calls.
		const target = renderer.getRenderTarget();
		const face = renderer.getActiveCubeFace();
		const level = renderer.getActiveMipmapLevel();
		const xrEnabled = renderer.xr.enabled;
		const autoClear = renderer.autoClear;
		const clearAlpha = renderer.getClearAlpha();
		renderer.getClearColor(this.clearColor);
		try {
			renderer.xr.enabled = false;
			renderer.autoClear = false;
			renderer.setClearColor(0, 0);
			this.drawMask(renderer, left, this.targets[0], this.material.uniforms.leftStep.value);
			this.drawMask(renderer, right, this.targets[1], this.material.uniforms.rightStep.value);
			this.overlay.visible = true;
			this.armSurface.visible = false;
		} catch (error) {
			this.failed = true;
			console.warn("[MRS_VR] Arm silhouette disabled:", error);
		} finally {
			renderer.setRenderTarget(target, face, level);
			renderer.setClearColor(this.clearColor, clearAlpha);
			renderer.autoClear = autoClear;
			renderer.xr.enabled = xrEnabled;
		}
	}

	private drawMask(
		renderer: WebGLRenderer, eye: Camera & { viewport?: { z: number; w: number } },
		target: WebGLRenderTarget, stepUV: Vector2,
	) {
		const { z: width, w: height } = eye.viewport!;
		const scale = Math.min(1, MASK_LIMIT / Math.max(width, height));
		const maskWidth = Math.max(1, Math.round(width * scale));
		const maskHeight = Math.max(1, Math.round(height * scale));
		if (target.width !== maskWidth || target.height !== maskHeight) target.setSize(maskWidth, maskHeight);
		stepUV.set(CONTOUR_WIDTH / width, CONTOUR_WIDTH / height);

		for (const { source, mask } of this.pairs) {
			let node: Object3D | null = source;
			while (node && node.visible && node !== this.root) node = node.parent;
			mask.visible = node === this.root && source.layers.test(eye.layers);
			if (mask.visible) {
				mask.matrix.copy(source.matrixWorld);
				mask.matrixWorldNeedsUpdate = true;
			}
		}
		this.maskCamera.matrix.copy(eye.matrixWorld);
		this.maskCamera.matrixWorldNeedsUpdate = true;
		this.maskCamera.projectionMatrix.copy(eye.projectionMatrix);
		this.maskCamera.projectionMatrixInverse.copy(eye.projectionMatrixInverse);
		renderer.setRenderTarget(target);
		renderer.clear(true, false, false);
		renderer.render(this.maskScene, this.maskCamera);
	}

	dispose() {
		this.armSurface.visible = true;
		if (this.scene.onBeforeRender === this.beforeRender) this.scene.onBeforeRender = this.previousRender;
		this.overlay.removeFromParent();
		this.overlay.geometry.dispose();
		this.material.dispose();
		this.maskMaterial.dispose();
		for (const target of this.targets) target.dispose();
	}
}
