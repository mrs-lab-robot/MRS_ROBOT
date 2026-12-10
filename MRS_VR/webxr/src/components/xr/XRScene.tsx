"use client";

import { ReferenceSpaceType } from "@iwsdk/core";
import { useCallback, useEffect, useRef } from "react";
import type { XRMode } from "@/app/page";
import { initWorld } from "@/xr";
import { TeleopSystem } from "@/xr/teleop_system";

type XRSceneProps = {
	mode: XRMode;
	session: XRSession | null;
	onReady?: () => void;
	onError?: (message: string) => void;
	onExit?: () => void;
};

type XRWorld = Awaited<ReturnType<typeof initWorld>>;

export function XRScene({ mode, session, onReady, onError, onExit }: XRSceneProps) {
	const containerRef = useRef<HTMLDivElement>(null);
	const worldRef = useRef<XRWorld | null>(null);
	const onErrorRef = useRef<XRSceneProps["onError"]>(onError);
	const onExitRef = useRef<XRSceneProps["onExit"]>(onExit);
	const onReadyRef = useRef<XRSceneProps["onReady"]>(onReady);

	useEffect(() => {
		onErrorRef.current = onError;
		onExitRef.current = onExit;
		onReadyRef.current = onReady;
	}, [onError, onExit, onReady]);

	const reportError = useCallback((message: string) => {
		console.error(`[XRScene] ${message}`);
		onErrorRef.current?.(message);
	}, []);

	const cleanupAndExit = useCallback(() => {
		const world = worldRef.current;
		if (world) {
			cleanupWorld(world);
			worldRef.current = null;
		}
		onExitRef.current?.();
	}, []);

	useEffect(() => {
		const container = containerRef.current;
		if (!container) return;
		let isMounted = true;
		void initWorld(container, true).then((world) => {
			if (!isMounted) {
				cleanupWorld(world);
				return;
			}
			worldRef.current = world;
			onReadyRef.current?.();
		}).catch((error) => {
			if (isMounted) reportError(error instanceof Error ? error.message : "场景初始化失败");
		});
		return () => {
			isMounted = false;
			if (worldRef.current) {
				cleanupWorld(worldRef.current);
				worldRef.current = null;
			}
		};
	}, [reportError]);

	useEffect(() => {
		const world = worldRef.current;
		if (!world || !session || !mode) return;

		let isMounted = true;
		const onSessionEnd = () => {
			if (isMounted) cleanupAndExit();
		};
		session.addEventListener("end", onSessionEnd, { once: true });

		const setup = async () => {
			try {
				const background = world.scene.getObjectByName("mrs-vr-background");
				if (background) background.visible = mode === "vr";
				world.renderer.xr.setReferenceSpaceType(ReferenceSpaceType.LocalFloor);
				await world.renderer.xr.setSession(session);
				if (!isMounted) return;
				world.session = session;
			} catch (err) {
				if (!isMounted) return;
				console.error("[XRScene] Failed to initialize:", err);
				reportError(
					err instanceof Error ? err.message : "Failed to initialize XR",
				);
				await session.end().catch(() => {});
				cleanupAndExit();
			}
		};

		void setup();

		return () => {
			isMounted = false;
			session.removeEventListener("end", onSessionEnd);
			void session.end().catch(() => {});
			if (worldRef.current) {
				cleanupWorld(worldRef.current);
				worldRef.current = null;
			}
		};
	}, [mode, session, reportError, cleanupAndExit]);

	return (
		<div className="fixed inset-0 z-0" style={{ visibility: session ? "visible" : "hidden" }} data-testid="xr-scene">
			<div ref={containerRef} className="absolute inset-0" />
		</div>
	);
}

function cleanupWorld(world: XRWorld) {
	try {
		world.getSystem(TeleopSystem)?.release();
		// biome-ignore lint/suspicious/noExplicitAny: Temporary retrieval for cleanup
		const videoClients = (world as any)._videoClients as { close: () => void } | undefined;
		videoClients?.close();

		world.renderer.setAnimationLoop(null);
		for (const system of world.getSystems()) system.destroy();
		world.renderer.dispose();
	} catch (err) {
		console.warn("[XRScene] Error during world cleanup:", err);
	}
}
