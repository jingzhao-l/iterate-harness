export type ThemeConfig = {
	name: string;
	colors: {
		primary: string;
		secondary: string;
		accent: string;
		foreground: string;
		background: string;
		muted: string;
		success: string;
		warning: string;
		error: string;
		info: string;
	};
	icons: {
		spinner: string[];
		tool: string;
		assistant: string;
		user: string;
		system: string;
		success: string;
		error: string;
	};
};

export const defaultTheme: ThemeConfig = {
	name: 'default',
	colors: {
		primary: 'cyan',
		secondary: 'white',
		accent: 'cyan',
		foreground: 'white',
		background: 'black',
		muted: 'gray',
		success: 'green',
		warning: 'yellow',
		error: 'red',
		info: 'blue',
	},
	icons: {
		spinner: ['⠋', '⠙', '⠹', '⠸', '⠼', '⠴', '⠦', '⠧', '⠇', '⠏'],
		tool: '  ⏵ ',
		assistant: '⏺ ',
		user: '> ',
		system: 'ℹ ',
		success: '✓ ',
		error: '✗ ',
	},
};

export const darkTheme: ThemeConfig = {
	name: 'dark',
	colors: {
		primary: '#7aa2f7',
		secondary: '#c0caf5',
		accent: '#bb9af7',
		foreground: '#c0caf5',
		background: '#1a1b26',
		muted: '#565f89',
		success: '#9ece6a',
		warning: '#e0af68',
		error: '#f7768e',
		info: '#7dcfff',
	},
	icons: {
		spinner: ['⠋', '⠙', '⠹', '⠸', '⠼', '⠴', '⠦', '⠧', '⠇', '⠏'],
		tool: '  ⏵ ',
		assistant: '⏺ ',
		user: '> ',
		system: 'ℹ ',
		success: '✓ ',
		error: '✗ ',
	},
};

export const minimalTheme: ThemeConfig = {
	name: 'minimal',
	colors: {
		primary: 'white',
		secondary: 'white',
		accent: 'white',
		foreground: 'white',
		background: 'black',
		muted: 'gray',
		success: 'white',
		warning: 'white',
		error: 'white',
		info: 'white',
	},
	icons: {
		spinner: ['-', '\\', '|', '/'],
		tool: '  > ',
		assistant: ': ',
		user: '> ',
		system: '# ',
		success: '+ ',
		error: '! ',
	},
};

export const cyberpunkTheme: ThemeConfig = {
	name: 'cyberpunk',
	colors: {
		primary: '#ff007c',
		secondary: '#00fff9',
		accent: '#ffe600',
		foreground: '#00fff9',
		background: '#0d0d0d',
		muted: '#444444',
		success: '#00ff41',
		warning: '#ffe600',
		error: '#ff003c',
		info: '#00fff9',
	},
	icons: {
		spinner: ['◐', '◓', '◑', '◒'],
		tool: '  ▶ ',
		assistant: '◆ ',
		user: '▸ ',
		system: '⚡ ',
		success: '✦ ',
		error: '✖ ',
	},
};

export const solarizedTheme: ThemeConfig = {
	name: 'solarized',
	colors: {
		primary: '#268bd2',
		secondary: '#839496',
		accent: '#2aa198',
		foreground: '#839496',
		background: '#002b36',
		muted: '#586e75',
		success: '#859900',
		warning: '#b58900',
		error: '#dc322f',
		info: '#268bd2',
	},
	icons: {
		spinner: ['⠋', '⠙', '⠹', '⠸', '⠼', '⠴', '⠦', '⠧', '⠇', '⠏'],
		tool: '  ⏵ ',
		assistant: '⏺ ',
		user: '> ',
		system: 'ℹ ',
		success: '✓ ',
		error: '✗ ',
	},
};

export const BUILTIN_THEMES: Record<string, ThemeConfig> = {
	default: defaultTheme,
	dark: darkTheme,
	minimal: minimalTheme,
	cyberpunk: cyberpunkTheme,
	solarized: solarizedTheme,
};

export function getTheme(name: string): ThemeConfig {
	return BUILTIN_THEMES[name] ?? defaultTheme;
}

function asString(value: unknown): string | null {
	return typeof value === 'string' && value.length > 0 ? value : null;
}

/**
 * Convert the backend `theme_config` payload into a renderable palette.
 *
 * Only custom themes are sent (builtin names resolve locally), and the payload
 * intentionally carries a partial palette: every missing slot falls back to
 * the default theme so an older backend cannot produce `undefined` colors.
 * Returns `null` when the payload is not a usable object.
 */
export function themeFromPayload(payload: unknown): ThemeConfig | null {
	if (!payload || typeof payload !== 'object') {
		return null;
	}
	const raw = payload as Record<string, unknown>;
	const name = asString(raw.name);
	if (!name) {
		return null;
	}
	const colors = (raw.colors && typeof raw.colors === 'object' ? raw.colors : {}) as Record<
		string,
		unknown
	>;
	const icons = (raw.icons && typeof raw.icons === 'object' ? raw.icons : {}) as Record<
		string,
		unknown
	>;
	const spinnerValue = icons.spinner;
	const spinner =
		Array.isArray(spinnerValue) && spinnerValue.length > 0
			? spinnerValue.filter((frame): frame is string => typeof frame === 'string')
			: typeof spinnerValue === 'string'
				? [spinnerValue]
				: defaultTheme.icons.spinner;

	return {
		name,
		colors: {
			primary: asString(colors.primary) ?? defaultTheme.colors.primary,
			secondary: asString(colors.secondary) ?? defaultTheme.colors.secondary,
			accent: asString(colors.accent) ?? defaultTheme.colors.accent,
			foreground: asString(colors.foreground) ?? defaultTheme.colors.foreground,
			background: asString(colors.background) ?? defaultTheme.colors.background,
			muted: asString(colors.muted) ?? defaultTheme.colors.muted,
			success: asString(colors.success) ?? defaultTheme.colors.success,
			warning: asString(colors.warning) ?? defaultTheme.colors.warning,
			error: asString(colors.error) ?? defaultTheme.colors.error,
			info: asString(colors.info) ?? defaultTheme.colors.info,
		},
		icons: {
			spinner: spinner.length > 0 ? spinner : defaultTheme.icons.spinner,
			tool: asString(icons.tool) ?? defaultTheme.icons.tool,
			assistant: asString(icons.assistant) ?? defaultTheme.icons.assistant,
			user: asString(icons.user) ?? defaultTheme.icons.user,
			system: asString(icons.system) ?? defaultTheme.icons.system,
			success: asString(icons.success) ?? defaultTheme.icons.success,
			error: asString(icons.error) ?? defaultTheme.icons.error,
		},
	};
}
