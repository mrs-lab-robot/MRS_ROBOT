import type { Metadata } from "next";
import { Inter } from "next/font/google";
import "./globals.css";
import { cn } from "@/lib/utils";

const inter = Inter({ subsets: ["latin"] });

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
					inter.className,
					"min-h-screen bg-background font-sans antialiased",
				)}
			>
				{children}
			</body>
		</html>
	);
}
