import React, {createContext, useContext, useState} from 'react';

import {
	type ThemeConfig,
	BUILTIN_THEMES,
	defaultTheme,
	getTheme,
	themeFromPayload,
} from './builtinThemes.js';

export type {ThemeConfig};

type ThemeContextValue = {
	theme: ThemeConfig;
	setThemeName: (name: string) => void;
	setThemeConfig: (payload: unknown) => void;
};

const ThemeContext = createContext<ThemeContextValue>({
	theme: defaultTheme,
	setThemeName: () => undefined,
	setThemeConfig: () => undefined,
});

export function ThemeProvider({
	children,
	initialTheme = 'default',
	initialThemeConfig = null,
}: {
	children: React.ReactNode;
	initialTheme?: string;
	initialThemeConfig?: unknown;
}): React.JSX.Element {
	const [theme, setTheme] = useState<ThemeConfig>(
		() => themeFromPayload(initialThemeConfig) ?? getTheme(initialTheme),
	);

	const setThemeName = (name: string): void => {
		const resolved = BUILTIN_THEMES[name] ?? defaultTheme;
		setTheme(resolved);
	};

	// Custom palettes are not part of the frontend bundle; the backend ships
	// them through `theme_config`. A malformed payload is ignored so a bad
	// custom theme can never blank the terminal.
	const setThemeConfig = (payload: unknown): void => {
		const resolved = themeFromPayload(payload);
		if (resolved) {
			setTheme(resolved);
		}
	};

	return (
		<ThemeContext.Provider value={{theme, setThemeName, setThemeConfig}}>
			{children}
		</ThemeContext.Provider>
	);
}

export function useTheme(): ThemeContextValue {
	return useContext(ThemeContext);
}
