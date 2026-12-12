// Parsing and matching for the persisted keybinding map.
//
// The backend resolves `keybindings.json` into `{ "<key>": "<action>" }` and
// ships it in every state snapshot. Until now the React terminal ignored that
// map entirely: only hard-coded Ctrl+C worked, so `ctrl+l` / `ctrl+k` /
// `ctrl+v` / `ctrl+t` were inert and a custom binding could never fire. This
// module is the pure half of the fix — no React, no Ink — so the parsing rules
// are testable with `node:test` and reusable by any future frontend surface.

export type InkKeyLike = {
	upArrow?: boolean;
	downArrow?: boolean;
	leftArrow?: boolean;
	rightArrow?: boolean;
	pageDown?: boolean;
	pageUp?: boolean;
	return?: boolean;
	escape?: boolean;
	ctrl?: boolean;
	shift?: boolean;
	tab?: boolean;
	backspace?: boolean;
	delete?: boolean;
	meta?: boolean;
};

const MODIFIER_ALIASES: Record<string, string> = {
	ctrl: 'ctrl',
	control: 'ctrl',
	alt: 'alt',
	option: 'alt',
	opt: 'alt',
	shift: 'shift',
	meta: 'meta',
	cmd: 'meta',
	command: 'meta',
	super: 'meta',
	win: 'meta',
};

const NAMED_KEYS = new Set([
	'enter',
	'return',
	'escape',
	'esc',
	'tab',
	'space',
	'backspace',
	'delete',
	'insert',
	'home',
	'end',
	'pageup',
	'pagedown',
	'up',
	'down',
	'left',
	'right',
]);

export type ParsedBinding = {
	ctrl: boolean;
	alt: boolean;
	shift: boolean;
	meta: boolean;
	base: string;
};

/** Parse a persisted binding such as `ctrl+shift+p`; `null` when unusable. */
export function parseBinding(binding: string): ParsedBinding | null {
	const normalized = binding.trim().toLowerCase().replace(/\s+/g, '');
	if (!normalized) {
		return null;
	}
	const parts = normalized.split('+');
	if (parts.some((part) => part === '')) {
		return null;
	}
	const modifiers = new Set<string>();
	for (const part of parts.slice(0, -1)) {
		const modifier = MODIFIER_ALIASES[part];
		if (!modifier) {
			return null;
		}
		modifiers.add(modifier);
	}
	const rawBase = parts[parts.length - 1];
	const base = rawBase === 'return' ? 'enter' : rawBase === 'esc' ? 'escape' : rawBase;
	if (base.length > 1 && !NAMED_KEYS.has(rawBase) && !/^f([1-9]|1[0-9]|2[0-4])$/.test(base)) {
		return null;
	}
	return {
		ctrl: modifiers.has('ctrl'),
		alt: modifiers.has('alt'),
		shift: modifiers.has('shift'),
		meta: modifiers.has('meta'),
		base,
	};
}

/** The logical key name Ink reported, or `null` for an unmapped chunk. */
function pressedBase(chunk: string, key: InkKeyLike): string | null {
	if (key.return) return 'enter';
	if (key.escape) return 'escape';
	if (key.tab) return 'tab';
	if (key.backspace) return 'backspace';
	if (key.delete) return 'delete';
	if (key.upArrow) return 'up';
	if (key.downArrow) return 'down';
	if (key.leftArrow) return 'left';
	if (key.rightArrow) return 'right';
	if (key.pageUp) return 'pageup';
	if (key.pageDown) return 'pagedown';
	if (chunk === ' ') return 'space';
	if (chunk.length === 1) return chunk.toLowerCase();
	return null;
}

/** True when a single key event satisfies a persisted binding. */
export function matchesBinding(
	binding: string,
	chunk: string,
	key: InkKeyLike,
): boolean {
	const parsed = parseBinding(binding);
	if (!parsed) {
		return false;
	}
	if (pressedBase(chunk, key) !== parsed.base) {
		return false;
	}
	// Unmodified printable keys belong to the text input, never to an action.
	if (parsed.base.length === 1 && !parsed.ctrl && !parsed.alt && !parsed.meta) {
		return false;
	}
	if (parsed.ctrl !== Boolean(key.ctrl)) {
		return false;
	}
	if (parsed.shift !== Boolean(key.shift)) {
		return false;
	}
	const wantsMeta = parsed.alt || parsed.meta;
	// Ink reports Alt/Option as `meta`; treat both spellings as the same chord.
	// It also forces `meta` for a bare Escape, so ignore META for that base.
	if (parsed.base !== 'escape' && wantsMeta !== Boolean(key.meta)) {
		return false;
	}
	return true;
}

/** First action bound to the pressed key, or `null`. */
export function actionForKey(
	bindings: Record<string, string> | null | undefined,
	chunk: string,
	key: InkKeyLike,
): string | null {
	if (!bindings) {
		return null;
	}
	for (const [binding, action] of Object.entries(bindings)) {
		if (typeof action === 'string' && matchesBinding(binding, chunk, key)) {
			return action;
		}
	}
	return null;
}

/** Every key bound to one action, in file order. */
export function keysForAction(
	bindings: Record<string, string> | null | undefined,
	action: string,
): string[] {
	if (!bindings) {
		return [];
	}
	return Object.entries(bindings)
		.filter(([, value]) => value === action)
		.map(([binding]) => binding);
}

/** Compact human hint for one action (`ctrl+t`), or an empty string. */
export function hintForAction(
	bindings: Record<string, string> | null | undefined,
	action: string,
): string {
	return keysForAction(bindings, action).join(', ');
}
