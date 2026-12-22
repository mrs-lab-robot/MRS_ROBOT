import {
	ArrayCamera, Camera, Color, CustomBlending, DepthTexture, DoubleSide, EdgesGeometry,
	Float32BufferAttribute, InstancedBufferAttribute, InstancedBufferGeometry, MaxEquation,
	Mesh, MeshBasicMaterial, OneFactor, PlaneGeometry, Scene, ShaderMaterial,
	UnsignedIntType, Vector2, WebGLRenderTarget, type BufferGeometry, type Object3D, type WebGLRenderer,
} from "three";

import { armPartId, DEFAULT_ARM_RENDER_STYLE, readArmRenderStyle, type ArmRenderStyle } from "./arm_render_style";
import { detailMaskVertex, detailMaskFragment, overlayVertex, overlayFragment, rawEdgeVertex, rawEdgeFragment } from "./arm_render_shaders";

const MASK_LIMIT = 720;
const DETAIL_MASK_LIMIT = 1024;
const STYLE_POLL_MS = 1500;

/** Contour of the combined arm silhouette, evaluated separately for each eye. */
export class ImmersiveArmSilhouette {
	private readonly maskScene = new Scene();
	private readonly maskCamera = new Camera();
	private readonly maskMaterial = new MeshBasicMaterial({ color: 0xffffff, toneMapped: false, depthTest: false, depthWrite: false });
	private readonly detailMaskMaterial = new ShaderMaterial({
		vertexShader: detailMaskVertex, fragmentShader: detailMaskFragment,
		toneMapped: false, depthTest: true, depthWrite: true,
		uniforms: { partId: { value: 1 } },
	});
	private readonly targets = [0, 1].map(() => new WebGLRenderTarget(1, 1, {
		depthBuffer: true, stencilBuffer: false,
		depthTexture: new DepthTexture(1, 1, UnsignedIntType),
	}));
	private readonly edgeScene = new Scene();
	private readonly edgeTargets = [0, 1].map(() => new WebGLRenderTarget(1, 1, {
		depthBuffer: false, stencilBuffer: false,
	}));
	private readonly edgeMaterial = new ShaderMaterial({
		vertexShader: rawEdgeVertex, fragmentShader: rawEdgeFragment,
		toneMapped: false, transparent: true, side: DoubleSide,
		depthTest: false, depthWrite: false, blending: CustomBlending,
		blendEquation: MaxEquation, blendSrc: OneFactor, blendDst: OneFactor,
		blendEquationAlpha: MaxEquation, blendSrcAlpha: OneFactor, blendDstAlpha: OneFactor,
		uniforms: {
			surfaceDepth: { value: this.targets[0].depthTexture },
			targetSize: { value: new Vector2() },
			depthCoefficients: { value: new Vector2() },
			lineWidth: { value: 1.2 },
			maxBehind: { value: -1 },
		},
	});
	private readonly edgeGeometries = new Map<BufferGeometry, InstancedBufferGeometry>();
	private readonly material = new ShaderMaterial({
		vertexShader: overlayVertex, fragmentShader: overlayFragment, transparent: true, toneMapped: false,
		depthTest: false, depthWrite: false,
		uniforms: {
			leftMask: { value: this.targets[0].texture },
			rightMask: { value: this.targets[1].texture },
			leftStep: { value: new Vector2() },
			rightStep: { value: new Vector2() },
			rightEye: { value: 0 },
			leftPixel: { value: new Vector2() },
			rightPixel: { value: new Vector2() },
			leftTexel: { value: new Vector2() },
			rightTexel: { value: new Vector2() },
			legacy: { value: true },
			ink: { value: new Color(0x293031) },
			fillColor: { value: new Color(0xd3d5d3) },
			rightInk: { value: new Color(0x293031) },
			jointInk: { value: new Color(0x293031) },
			rightJointInk: { value: new Color(0x293031) },
			rightFillColor: { value: new Color(0xd3d5d3) },
			haloInk: { value: new Color(0x252d32) },
			contourOpacity: { value: 0.92 },
			fillOpacity: { value: 0.10 },
			outerWidth: { value: 4 },
			seamWidth: { value: 0 },
			seamOpacity: { value: 0 },
			creaseWidth: { value: 0 },
			creaseOpacity: { value: 0 },
			majorCreaseSupport: { value: 0 },
			requiredSupportPairs: { value: 3 },
			useRawEdges: { value: false },
			leftRawEdges: { value: this.targets[0].texture },
			rightRawEdges: { value: this.targets[1].texture },
			suppressGripperCreases: { value: false },
			shading: { value: 0 },
			haloWidth: { value: 0 },
			haloOpacity: { value: 0 },
			bandWidth: { value: 0 },
			bandOpacity: { value: 0 },
		},
	});
	private readonly overlay = new Mesh(new PlaneGeometry(2, 2), this.material);
	private readonly pairs: { source: Mesh; mask: Mesh; edge?: Mesh }[] = [];
	private readonly previousRender: Scene["onBeforeRender"];
	private readonly beforeRender: Scene["onBeforeRender"];
	private readonly clearColor = new Color();
	private rightCamera: Camera | undefined;
	private failed = false;
	private style = DEFAULT_ARM_RENDER_STYLE;
	private lastPoll = -Infinity;
	private pollPending = false;
	private disposed = false;

	constructor(
		private readonly scene: Scene,
		private readonly root: Object3D,
		private readonly armSurface: MeshBasicMaterial,
	) {
		this.maskCamera.matrixAutoUpdate = false;
		root.traverse(node => {
			if (!(node instanceof Mesh) || node.material !== armSurface) return;
			const mask: Mesh = new Mesh(node.geometry, this.maskMaterial);
			mask.matrixAutoUpdate = false;
			const id = armPartId(node);
			mask.onBeforeRender = () => {
				if (mask.material === this.detailMaskMaterial) {
					this.detailMaskMaterial.uniforms.partId.value = id;
					this.detailMaskMaterial.uniformsNeedUpdate = true;
				}
			};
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

	private applyStyle(style: ArmRenderStyle) {
		this.style = style;
		const u = this.material.uniforms;
		u.legacy.value = style.id === "R00";
		u.ink.value.set(style.outline_color);
		u.fillColor.value.set(style.fill_color);
		u.rightInk.value.set(style.right_outline_color ?? style.outline_color);
		u.jointInk.value.set(style.joint_color ?? style.outline_color);
		u.rightJointInk.value.set(style.joint_color ?? style.right_outline_color ?? style.outline_color);
		u.rightFillColor.value.set(style.right_fill_color ?? style.fill_color);
		u.haloInk.value.set(style.halo_color ?? style.outline_color);
		u.contourOpacity.value = style.outer_opacity;
		u.fillOpacity.value = style.fill_opacity;
		u.outerWidth.value = style.outer_width_px;
		u.seamWidth.value = style.joint_width_px;
		u.seamOpacity.value = style.joint_opacity;
		u.creaseWidth.value = style.crease_width_px;
		u.creaseOpacity.value = style.crease_opacity;
		u.majorCreaseSupport.value = style.major_crease_support_px ?? 0;
		u.requiredSupportPairs.value = style.required_support_pairs ?? 3;
		u.useRawEdges.value = style.raw_edge_max_depth_mm !== undefined;
		u.leftRawEdges.value = u.useRawEdges.value ? this.edgeTargets[0].texture : this.targets[0].texture;
		u.rightRawEdges.value = u.useRawEdges.value ? this.edgeTargets[1].texture : this.targets[1].texture;
		u.suppressGripperCreases.value = style.suppress_gripper_creases ?? false;
		u.shading.value = style.shading;
		u.haloWidth.value = style.halo_width_px ?? 0;
		u.haloOpacity.value = style.halo_opacity ?? 0;
		u.bandWidth.value = style.joint_band_width_px ?? 0;
		u.bandOpacity.value = style.joint_band_extra_opacity ?? 0;
		this.armSurface.color.set(style.fill_color);
		this.armSurface.opacity = style.fill_opacity;
		this.failed = false;
		console.info("[MRS_VR] Arm render style:", style.id, style.name);
	}

	private pollStyle() {
		if (this.disposed || typeof window === "undefined" || this.pollPending) return;
		const now = performance.now();
		if (now - this.lastPoll < STYLE_POLL_MS) return;
		this.lastPoll = now;
		this.pollPending = true;
		void fetch("/ui/arm-render-style.json", { cache: "no-store" })
			.then(response => response.ok ? response.json() : null)
			.then(data => {
				const style = readArmRenderStyle(data);
				if (!this.disposed && style && style.id !== this.style.id) this.applyStyle(style);
			})
			.catch(() => { /* Keep the last valid display style if disconnected. */ })
			.finally(() => { this.pollPending = false; });
	}

	private prepare(renderer: WebGLRenderer, camera: Camera) {
		this.overlay.visible = false;
		this.armSurface.visible = true;
		if (!renderer.xr.isPresenting || !this.root.visible || !(camera instanceof ArrayCamera) || camera.cameras.length !== 2) return;
		this.pollStyle();
		if (this.failed) return;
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
			this.drawMask(renderer, left, this.targets[0], this.material.uniforms.leftStep.value,
				this.material.uniforms.leftPixel.value, this.material.uniforms.leftTexel.value, this.edgeTargets[0]);
			this.drawMask(renderer, right, this.targets[1], this.material.uniforms.rightStep.value,
				this.material.uniforms.rightPixel.value, this.material.uniforms.rightTexel.value, this.edgeTargets[1]);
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
		target: WebGLRenderTarget, stepUV: Vector2, pixelUV: Vector2, texelUV: Vector2,
		edgeTarget: WebGLRenderTarget,
	) {
		const { z: width, w: height } = eye.viewport!;
		const legacy = this.style.id === "R00";
		const limit = legacy ? MASK_LIMIT : DETAIL_MASK_LIMIT;
		const scale = Math.min(1, limit / Math.max(width, height));
		const maskWidth = Math.max(1, Math.round(width * scale));
		const maskHeight = Math.max(1, Math.round(height * scale));
		if (target.width !== maskWidth || target.height !== maskHeight) target.setSize(maskWidth, maskHeight);
		stepUV.set(this.style.outer_width_px / width, this.style.outer_width_px / height);
		// Candidate stroke widths are normalized to the 860px-wide design preview.
		pixelUV.set(1 / 860, width / (860 * height));
		texelUV.set(1 / maskWidth, 1 / maskHeight);

		for (const { source, mask } of this.pairs) {
			let node: Object3D | null = source;
			while (node && node.visible && node !== this.root) node = node.parent;
			mask.visible = node === this.root && source.layers.test(eye.layers);
			if (mask.visible) {
				mask.material = legacy ? this.maskMaterial : this.detailMaskMaterial;
				mask.matrix.copy(source.matrixWorld);
				mask.matrixWorldNeedsUpdate = true;
			}
		}
		this.maskCamera.matrix.copy(eye.matrixWorld);
		this.maskCamera.matrixWorldNeedsUpdate = true;
		this.maskCamera.projectionMatrix.copy(eye.projectionMatrix);
		this.maskCamera.projectionMatrixInverse.copy(eye.projectionMatrixInverse);
		renderer.setRenderTarget(target);
		// gl.clear respects the current depth write mask (the prior draw may be transparent).
		if (!legacy) renderer.state?.buffers.depth.setMask(true);
		renderer.clear(true, true, false);
		renderer.render(this.maskScene, this.maskCamera);
		if (this.style.raw_edge_max_depth_mm !== undefined) {
			this.drawRawEdges(renderer, target, edgeTarget, maskWidth, maskHeight, eye);
		}
	}

	/** Generate the A-style mesh edge list lazily, sharing it between eye clones.
	 * Instanced quads make the requested width independent of WebGL lineWidth.
	 */
	private edgeGeometry(source: BufferGeometry): InstancedBufferGeometry {
		const cached = this.edgeGeometries.get(source);
		if (cached) return cached;
		const edges = new EdgesGeometry(source, 35);
		const points = edges.getAttribute("position");
		const count = points.count / 2;
		const starts = new Float32Array(count * 3);
		const ends = new Float32Array(count * 3);
		for (let i = 0; i < count; i++) {
			const a = i * 2, b = a + 1;
			starts.set([points.getX(a), points.getY(a), points.getZ(a)], i * 3);
			ends.set([points.getX(b), points.getY(b), points.getZ(b)], i * 3);
		}
		edges.dispose();
		const geometry = new InstancedBufferGeometry();
		geometry.setAttribute("position", new Float32BufferAttribute([
			0,-1,0, 1,-1,0, 1,1,0, 0,-1,0, 1,1,0, 0,1,0,
		], 3));
		geometry.setAttribute("segmentStart", new InstancedBufferAttribute(starts, 3));
		geometry.setAttribute("segmentEnd", new InstancedBufferAttribute(ends, 3));
		geometry.instanceCount = count;
		this.edgeGeometries.set(source, geometry);
		return geometry;
	}

	private drawRawEdges(
		renderer: WebGLRenderer, surfaceTarget: WebGLRenderTarget, target: WebGLRenderTarget,
		width: number, height: number, eye: Camera,
	) {
		if (target.width !== width || target.height !== height) target.setSize(width, height);
		for (const pair of this.pairs) {
			if (!pair.edge && pair.mask.visible) {
				const edge = new Mesh(this.edgeGeometry(pair.source.geometry), this.edgeMaterial);
				edge.matrixAutoUpdate = false;
				edge.frustumCulled = false;
				this.edgeScene.add(edge);
				pair.edge = edge;
			}
			if (!pair.edge) continue;
			pair.edge.visible = pair.mask.visible;
			if (pair.edge.visible) {
				pair.edge.matrix.copy(pair.mask.matrix);
				pair.edge.matrixWorldNeedsUpdate = true;
			}
		}
		const u = this.edgeMaterial.uniforms;
		u.surfaceDepth.value = surfaceTarget.depthTexture;
		u.targetSize.value.set(width, height);
		u.depthCoefficients.value.set(eye.projectionMatrix.elements[10], eye.projectionMatrix.elements[14]);
		u.lineWidth.value = this.style.crease_width_px * width / 860;
		const behind = this.style.raw_edge_max_depth_mm!;
		u.maxBehind.value = behind < 0 ? -1 : behind / 1000;
		renderer.setRenderTarget(target);
		renderer.clear(true, false, false);
		renderer.render(this.edgeScene, this.maskCamera);
	}

	dispose() {
		this.disposed = true;
		this.armSurface.visible = true;
		if (this.scene.onBeforeRender === this.beforeRender) this.scene.onBeforeRender = this.previousRender;
		this.overlay.removeFromParent();
		this.overlay.geometry.dispose();
		this.material.dispose();
		this.maskMaterial.dispose();
		this.detailMaskMaterial.dispose();
		this.edgeMaterial.dispose();
		for (const geometry of this.edgeGeometries.values()) geometry.dispose();
		this.edgeGeometries.clear();
		this.edgeScene.clear();
		for (const target of [...this.targets, ...this.edgeTargets]) target.dispose();
	}
}
