"use client";

import { Label } from "@/components/ui/label";
import { useAppStore } from "@/lib/store";
import { Button } from "@/components/ui/button";
import { useEffect, useRef, useState } from "react";
import { getHeadImmersiveConfig, setImmersiveImageScale } from "@/xr/head_display_config";

export function HeadDisplaySettings() {
	const mode = useAppStore((state) => state.headDisplay.mode);
	const setDisplay = useAppStore((state) => state.setHeadDisplay);
	const screen = getHeadImmersiveConfig().perspectiveScreen;
	const verticalFov = 2 * Math.atan(Math.tan(screen.horizontalFovDeg * Math.PI / 360)
		* screen.aspectHeight / screen.aspectWidth) * 180 / Math.PI;
	const [draft, setDraft] = useState("1");
	const [scale, setScale] = useState(1);
	const [ready, setReady] = useState(false);
	const [busy, setBusy] = useState(false);
	const [message, setMessage] = useState("");
	const [calibration, setCalibration] = useState("");
	const dirty = useRef(false);
	const scaleInput = useRef<HTMLInputElement>(null);
	const insertDecimalPoint = () => {
		const input = scaleInput.current;
		const start = input?.selectionStart ?? draft.length;
		const end = input?.selectionEnd ?? start;
		const value = `${draft.slice(0, start)}.${draft.slice(end)}`;
		if (value.split(".").length > 2) return;
		dirty.current = true;
		setDraft(value);
		window.requestAnimationFrame(() => {
			input?.focus();
			input?.setSelectionRange(start + 1, start + 1);
		});
	};
	useEffect(() => {
		const controller = new AbortController();
		const refresh = async () => {
			try {
				const response = await fetch("/api/head-immersive-config", { cache: "no-store", signal: controller.signal });
				if (!response.ok) return;
				const config = await response.json();
				const selected = config.calibration;
				const loaded = getHeadImmersiveConfig().calibration;
				setCalibration(selected ? `标定 ${selected.profile} · ${selected.method} · 静态比较，未验收。${
					loaded?.profile !== selected.profile ? "方案已改变，请刷新页面。" :
					loaded?.videoReady !== selected.videoReady ? "图传状态已改变，请刷新页面。" :
					selected.videoReady ? "图传映射已匹配。" : "请启动或重启头部图传，并刷新页面。"}` :
					loaded ? "已关闭标定，请重启头部图传并刷新页面。" : "默认显示：未加载标定方案。");
				const value = config.imageScale ?? 1;
				setImmersiveImageScale(value);
				setScale(value);
				setReady(true);
				if (!dirty.current) setDraft(String(value));
			} catch { /* Keep the last saved value during a temporary disconnect. */ }
		};
		void refresh();
		const timer = window.setInterval(() => void refresh(), 2000);
		return () => { controller.abort(); window.clearInterval(timer); };
	}, []);
	const applyScale = async (value: number) => {
		if (!Number.isFinite(value) || value < 0.1 || value > 4) {
			setMessage("请输入 0.1～4 之间的缩放数值");
			return;
		}
		setBusy(true);
		setMessage("");
		try {
			const response = await fetch("/api/head-immersive-config", {
				method: "PATCH", headers: { "Content-Type": "application/json" },
				body: JSON.stringify({ imageScale: value }),
			});
			const config = await response.json();
			if (!response.ok) throw new Error(config.error || "保存缩放失败");
			setImmersiveImageScale(config.imageScale);
			setScale(config.imageScale);
			setDraft(String(config.imageScale));
			dirty.current = false;
			setMessage("已保存；平面窗口尺寸约 2 秒内生效");
		} catch (error) {
			setMessage(error instanceof Error ? error.message : "保存缩放失败");
		} finally { setBusy(false); }
	};
	return <div className="border-t border-border/60 pt-4">
		<Label>头部画面模式</Label>
		{calibration && <p role="status" className="mt-2 text-xs leading-5 text-muted-foreground">{calibration}</p>}
		<div className="mt-2 flex flex-wrap gap-2">
			{([["immersive", "沉浸"], ["panel", "平面"]] as const).map(([value, label]) =>
				<Button key={value} type="button" id={value === "immersive" ? "head-immersive" : undefined}
					variant={mode === value ? "default" : "outline"} aria-pressed={mode === value}
					onClick={() => setDisplay({ mode: value })}>{label}</Button>)}
		</div>
		{mode === "immersive" && <p className="mt-3 text-xs leading-5 text-muted-foreground">原始经纬方向显示大范围环绕画面，固定为 1 倍，不受屏幕缩放值影响。</p>}
		{mode === "panel" && <p className="mt-3 text-xs leading-5 text-muted-foreground">固定取中央水平 {screen.horizontalFovDeg}°、垂直约 {verticalFov.toFixed(1)}°，显示在 16:9 平面屏幕上，外围内容裁去。替换原头部窗口，沿用工作区的定位和固定/跟随控制，转头不改变取景内容。</p>}
		{mode === "panel" && <form className="mt-4 space-y-3" onSubmit={(event) => { event.preventDefault(); void applyScale(Number(draft)); }}>
			<Label htmlFor="immersive-image-scale">平面窗口尺寸缩放</Label>
			<div className="flex flex-wrap items-center gap-2">
				<input ref={scaleInput} id="immersive-image-scale" type="text" inputMode="decimal" pattern="[0-9]*([.][0-9]*)?" required
					value={draft} disabled={busy} onChange={(event) => { dirty.current = true; setDraft(event.target.value); }}
					className="h-10 w-28 rounded-md border border-border bg-background px-3 text-sm" />
				<Button type="button" variant="outline" aria-label="输入小数点" disabled={busy}
					onPointerDown={(event) => event.preventDefault()} onClick={insertDecimalPoint}>.</Button>
				<Button type="submit" disabled={busy || !ready}>{busy ? "保存中…" : "应用并保存"}</Button>
				<Button type="button" variant="outline" disabled={busy || !ready} onClick={() => void applyScale(1)}>恢复 1</Button>
			</div>
			<p className="text-xs leading-5 text-muted-foreground">{ready ? `当前 ${scale} 倍。` : "正在读取当前值。"}1 为本模式基准屏幕尺寸；0.5 将屏幕宽高各缩小一半，取景内容和屏幕距离不变。设置保存在机器人，重启后保留。</p>
			<p className="text-xs leading-5 text-muted-foreground">窗口随现有工作区定位，可使用拖动、居中、固定/跟随和距离控制。缩放只改变头部窗口尺寸，不缩放沉浸球面、侧面面板或腕部画面。</p>
			{message && <p role="status" className="text-xs leading-5">{message}</p>}
		</form>}
	</div>;
}
