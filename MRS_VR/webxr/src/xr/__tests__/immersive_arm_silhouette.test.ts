import {
	ArrayCamera, BoxGeometry, Color, Group, Mesh, MeshBasicMaterial, PerspectiveCamera,
	Scene, Vector4, WebGLRenderTarget,
} from "three";
import { describe, expect, it } from "vitest";
import { ImmersiveArmSilhouette } from "../immersive_arm_silhouette";

describe("immersive arm silhouette", () => {
	it("renders the original surface into separate eye masks and restores the main framebuffer", () => {
		const scene = new Scene();
		const root = new Group();
		scene.add(root);
		const geo = new BoxGeometry();
		const fill = new MeshBasicMaterial();
		const registered = [1, 2].map((layer) => {
			const part = new Mesh(geo, fill);
			part.layers.set(layer);
			part.position.x = layer;
			root.add(part);
			return part;
		});
		scene.updateMatrixWorld(true);

		const cameras = [1, 2].map(layer => {
			const eye = new PerspectiveCamera();
			eye.layers.enable(layer);
			eye.viewport = new Vector4(0, 0, 1440, 1600);
			return eye;
		});
		const camera = new ArrayCamera(cameras);
		const originalTarget = new WebGLRenderTarget(1440, 1600);
		let target = originalTarget;
		let clearAlpha = 1;
		const passes: number[][] = [];
		const renderer = {
			xr: { isPresenting: true, enabled: true },
			autoClear: true,
			getRenderTarget: () => target,
			getActiveCubeFace: () => 0,
			getActiveMipmapLevel: () => 0,
			getClearAlpha: () => clearAlpha,
			getClearColor: (color: Color) => color.set(0x122130),
			setClearColor: (_color: number | Color, alpha: number) => { clearAlpha = alpha; },
			setRenderTarget: (value: WebGLRenderTarget) => { target = value; },
			clear() {},
			render(maskScene: Scene) {
				expect(this.xr.enabled).toBe(false);
				expect(this.autoClear).toBe(false);
				expect(target.height).toBe(720);
				passes.push(maskScene.children.filter(node => node.visible).map(node => node.matrix.elements[12]));
			},
		};

		const priorHook = scene.onBeforeRender;
		const outline = new ImmersiveArmSilhouette(scene, root, fill);
		Reflect.apply(scene.onBeforeRender, scene, [renderer, scene, camera, originalTarget]);
		expect(passes).toEqual([[1], [2]]);
		expect(target).toBe(originalTarget);
		expect(renderer.xr.enabled).toBe(true);
		expect(renderer.autoClear).toBe(true);
		expect(clearAlpha).toBe(1);
		registered.forEach(part => expect(part.geometry).toBe(geo));
		expect(scene.getObjectByName("immersive-arm-silhouette")?.visible).toBe(true);
		expect(fill.visible).toBe(false);

		root.visible = false;
		Reflect.apply(scene.onBeforeRender, scene, [renderer, scene, camera, originalTarget]);
		expect(scene.getObjectByName("immersive-arm-silhouette")?.visible).toBe(false);
		expect(fill.visible).toBe(true);
		expect(passes.length).toBe(2);

		outline.dispose();
		expect(scene.onBeforeRender).toBe(priorHook);
		originalTarget.dispose();
		fill.dispose();
		geo.dispose();
	});
});
