"use client";

import { ArrowUpRight, Box, Glasses, Monitor } from "lucide-react";
import dynamic from "next/dynamic";
import { useCallback, useEffect, useState } from "react";
import { CollectionPanel } from "@/components/dashboard/CollectionPanel";
import { connectCollection } from "@/xr/collection";
import { AdvancedSettingsPanel } from "@/components/dashboard/AdvancedSettingsPanel";
import { CameraSettingsPanel } from "@/components/dashboard/CameraSettingsPanel";
import { TeleopPanel } from "@/components/dashboard/TeleopPanel";
import { RobotSettingsPanel } from "@/components/dashboard/RobotSettingsPanel";
import { Button } from "@/components/ui/button";

const XRScene = dynamic(
	() => import("@/components/xr/XRScene").then((mod) => mod.XRScene),
	{ ssr: false },
);

export type XRMode = "vr" | "passthrough" | null;

export default function Home() {
	useEffect(() => connectCollection(), []);
	const [xrError, setXrError] = useState<string | null>(null);
	const [selectedMode, setSelectedMode] = useState<XRMode>(null);
	const [session, setSession] = useState<XRSession | null>(null);
	const [starting, setStarting] = useState(false);
	const [sceneReady, setSceneReady] = useState(false);
	const [sceneGeneration, setSceneGeneration] = useState(0);

	const requestXR = useCallback(async (mode: Exclude<XRMode, null>) => {
		if (!sceneReady) return;
		setXrError(null);
		if (!window.isSecureContext || !navigator.xr) {
			setXrError("请在支持 WebXR 的头显浏览器中，通过可信 HTTPS 打开页面。");
			return;
		}
		setStarting(true);
		try {
			const nextSession = await navigator.xr.requestSession(
				mode === "vr" ? "immersive-vr" : "immersive-ar",
				{
					requiredFeatures: ["local-floor"],
					optionalFeatures: ["layers"],
				},
			);
			setSession(nextSession);
			setSelectedMode(mode);
		} catch (error) {
			setXrError(error instanceof Error ? error.message : "无法启动 XR 会话");
		} finally {
			setStarting(false);
		}
	}, [sceneReady]);

	const handleReady = useCallback(() => setSceneReady(true), []);

	const handleEnterVR = useCallback(() => {
		void requestXR("vr");
	}, [requestXR]);

	const handleEnterPassthrough = useCallback(() => {
		void requestXR("passthrough");
	}, [requestXR]);

	const handleExit = useCallback(() => {
		setSceneReady(false);
		setSelectedMode(null);
		setSession(null);
		setSceneGeneration((generation) => generation + 1);
	}, []);

	return (
		<main className={selectedMode ? "min-h-screen" : "console-shell min-h-screen px-5 py-6 sm:px-10 sm:py-8"}>
			<XRScene
				key={sceneGeneration}
				mode={selectedMode}
				session={session}
				onReady={handleReady}
				onError={(message) => setXrError(message)}
				onExit={handleExit}
			/>
			<div className={selectedMode ? "hidden" : "relative z-10 mx-auto max-w-6xl"}>
				<header className="flex items-center justify-between border-b border-border/70 pb-6">
					<div className="flex items-center gap-3">
						<div className="flex h-10 w-10 items-center justify-center rounded-xl border border-primary/25 bg-primary/10 text-primary"><Box className="h-5 w-5" /></div>
						<div><p className="text-sm font-semibold">OpenFlex <span className="ml-1 font-normal text-muted-foreground">VR</span></p></div>
					</div>
					<span className="rounded-full border border-border px-3 py-1.5 text-xs text-muted-foreground">WebXR 控制台</span>
				</header>
				<section className="grid items-center gap-8 py-10 md:grid-cols-[1fr_auto] md:py-12">
					<div className="max-w-xl space-y-4">
						<h1 className="text-3xl font-medium leading-tight tracking-tight sm:text-4xl">本体遥操作</h1>
						<p className="text-sm leading-7 text-muted-foreground">选择 VR 或透视模式开始操作。</p>
					</div>
					<div className="space-y-3 md:min-w-80">
						<div className="grid grid-cols-2 gap-3">
							<Button size="lg" className="h-auto flex-col items-start gap-4 rounded-xl px-5 py-5" disabled={starting || !sceneReady} onClick={handleEnterVR}>
								<Monitor className="h-5 w-5" /><span className="flex w-full items-center justify-between gap-5">进入 VR<ArrowUpRight className="h-4 w-4" /></span>
							</Button>
							<Button size="lg" variant="outline" className="h-auto flex-col items-start gap-4 rounded-xl bg-card/70 px-5 py-5" disabled={starting || !sceneReady} onClick={handleEnterPassthrough}>
								<Glasses className="h-5 w-5 text-primary" /><span className="flex w-full items-center justify-between gap-5">透视模式<ArrowUpRight className="h-4 w-4 text-muted-foreground" /></span>
							</Button>
						</div>
						<p role="status" className="flex items-center gap-2 text-xs text-muted-foreground"><span className={sceneReady ? "h-1.5 w-1.5 rounded-full bg-primary" : "h-1.5 w-1.5 rounded-full bg-muted-foreground"} />{starting ? "正在进入沉浸模式…" : sceneReady ? "场景已准备，可进入 VR 或透视" : "正在准备场景，请稍候…"}</p>
					</div>
				</section>
				{xrError && <div role="alert" className="mb-6 rounded-xl border border-destructive/30 bg-destructive/5 px-4 py-3 text-sm"><span className="font-medium text-destructive">XR · </span>{xrError}</div>}
				<CollectionPanel />
				<div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)]">
					<TeleopPanel />
					<div className="space-y-5"><CameraSettingsPanel /><RobotSettingsPanel /><AdvancedSettingsPanel /></div>
				</div>
				<section className="mt-6 rounded-2xl border border-border/70 bg-background/40 px-6 py-5">
					<div className="mb-4 flex items-center justify-between"><h2 className="text-sm font-medium">手柄速查</h2><span className="console-eyebrow">QUICK GUIDE</span></div>
					<div className="grid gap-5 text-sm sm:grid-cols-2 lg:grid-cols-4">
						{[["握把 / 扳机", "按住握把跟随手臂；扳机按下张开，松开合上"], ["摇杆", "左手平移，右手旋转"], ["A / B 键", "双臂回零 / 切换头部控制"], ["X / Y 键", "按住控制升降"]].map(([key, description]) => <div key={key}><p className="mb-1.5 text-primary/90">{key}</p><p className="text-xs leading-5 text-muted-foreground">{description}</p></div>)}
					</div>
				</section>
				<footer className="py-6 text-[11px] text-muted-foreground/70">OpenFlex</footer>
			</div>
		</main>
	);
}
