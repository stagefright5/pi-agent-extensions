import type { ExtensionAPI, UsageRecord } from "@earendil-works/pi-coding-agent";

export type NestedUsage = UsageRecord["usage"];

export type UsageModelRef = {
	provider: string;
	model: string;
	note?: string;
};

/** Legacy custom-entry type retained for reading cost from older session transcripts. */
export const EXTENSION_USAGE_TYPE = "extension-model-usage";

/** Record UI-owned model usage with Pi's native usage entry so footer, /session, and status-bar all count it. */
export function recordExtensionUsage(
	pi: Pick<ExtensionAPI, "appendUsage">,
	kind: string,
	usage: NestedUsage | undefined,
	model?: UsageModelRef,
): void {
	if (!usage) return;
	pi.appendUsage({
		kind,
		provider: model?.provider || "unknown",
		model: model?.model || "unknown",
		usage,
		...(model?.note ? { note: model.note } : {}),
	});
}

/**
 * Account for reported usage even when a UI request is cancelled. The owning session aborts its
 * requests, then drains before its runtime is revoked. Never append late usage to a new session.
 * Providers that ignore abort or never return usage remain best-effort, not a billing ledger.
 */
export function createUsageTracker(pi: Pick<ExtensionAPI, "appendUsage">, kind: string) {
	let open = true;
	const pending = new Set<Promise<unknown>>();
	return {
		record(usage: NestedUsage | undefined, model?: UsageModelRef): void {
			if (open) recordExtensionUsage(pi, kind, usage, model);
		},
		track<T>(work: Promise<T>): Promise<T> {
			pending.add(work);
			const remove = () => {
				pending.delete(work);
			};
			void work.then(remove, remove);
			return work;
		},
		close(): void {
			open = false;
		},
		async drain(timeoutMs = 1000): Promise<void> {
			let timer: ReturnType<typeof setTimeout> | undefined;
			try {
				await Promise.race([
					Promise.allSettled(pending),
					new Promise<void>((resolve) => {
						timer = setTimeout(resolve, timeoutMs);
					}),
				]);
			} finally {
				clearTimeout(timer);
				open = false;
			}
		},
	};
}
