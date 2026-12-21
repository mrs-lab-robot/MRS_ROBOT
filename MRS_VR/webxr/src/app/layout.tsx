import type { Metadata } from "next";
import "./globals.css";
import { cn } from "@/lib/utils";

export const metadata: Metadata = {
	title: "OpenFlex · MRS VR",
	description: "OpenFlex 本体遥操作 WebXR 控制台",
};

export default function RootLayout({
	children,
}: Readonly<{
	children: React.ReactNode;
}>) {
	return (
		<html lang="zh-CN">
			<body
				className={cn(
					"min-h-screen bg-background font-sans antialiased",
				)}
			>
				{children}
			</body>
		</html>
	);
}
