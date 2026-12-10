import {
	createFindToolDefinition,
	createGrepToolDefinition,
	createLsToolDefinition,
	createReadToolDefinition,
	createWriteToolDefinition,
	type ExtensionAPI,
} from "@earendil-works/pi-coding-agent";
import { resolveRenderers, type NativeRendererIdentity } from "./tool-renderers.ts";
import { registerTerminalSurfaces } from "./terminal-surfaces.ts";

export default function obsidianUi(pi: ExtensionAPI): void {
	registerTerminalSurfaces(pi);
	// Factories only obtain native renderer identities; no tools are registered or executed.
	const natives = new Map<string, NativeRendererIdentity>(
		[
			createReadToolDefinition(process.cwd()),
			createWriteToolDefinition(process.cwd()),
			createGrepToolDefinition(process.cwd()),
			createFindToolDefinition(process.cwd()),
			createLsToolDefinition(process.cwd()),
		].map((tool) => [tool.name, tool]),
	);
	pi.registerToolRenderer((name, next) => resolveRenderers(name, next(), natives));
}
