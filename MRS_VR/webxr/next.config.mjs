import { fileURLToPath } from "node:url";

/** @type {import('next').NextConfig} */
const nextConfig = {
	output: "export",
	turbopack: { root: fileURLToPath(new URL("..", import.meta.url)) },
	// Optional: If you have existing code that relies on window/document in
	// global scope during build reactStrictMode: true,
};

export default nextConfig;
