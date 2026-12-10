"use client";

import { Check, Circle } from "lucide-react";
import { useAppStore } from "@/lib/store";
import { collectionPhaseLabel } from "@/xr/collection";

export function CollectionPanel() {
	const collection = useAppStore((state) => state.collection);
	const prepared = !["offline", "idle", "unsupported", "stopped"].includes(collection.phase);
	return (
		<section className="console-card mb-5 rounded-2xl border border-border p-6">
			<div className="flex flex-wrap items-center justify-between gap-3">
				<h2 className="text-lg font-medium">采集准备</h2>
				<span className={`flex items-center gap-2 text-sm ${prepared ? "text-emerald-700" : "text-muted-foreground"}`}>
					{prepared ? <Check className="h-4 w-4" /> : <Circle className="h-3 w-3" />}{collectionPhaseLabel(collection)}
				</span>
			</div>
			<p className="mt-3 text-sm leading-7 text-muted-foreground">在桌面采集页面设置数据集、传感器、集数与时长，点击「准备 VR 采集」。进入沉浸模式后，可开始采集、保存本集、重录和结束采集。</p>
			{collection.total > 0 && <p className="mt-3 text-sm">已保存 {collection.saved} / {collection.total} 集{collection.current > 0 && collection.phase !== "completed" ? ` · 当前第 ${collection.current} 集` : ""}</p>}
		</section>
	);
}
