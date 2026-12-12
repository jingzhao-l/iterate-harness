import React from 'react';
import {Box, Text} from 'ink';

export type TodoItem = {
	text: string;
	checked: boolean;
};

function parseTodoItems(markdown: string): TodoItem[] {
	const lines = markdown.split('\n');
	const items: TodoItem[] = [];
	for (const line of lines) {
		const m = line.match(/^\s*-\s+\[([ xX])\]\s+(.+)/);
		if (m) {
			items.push({checked: m[1].toLowerCase() === 'x', text: m[2].trim()});
		}
	}
	return items;
}

function TodoPanelInner({
	markdown,
	compact = false,
	toggleHint = '',
}: {
	markdown: string;
	compact?: boolean;
	toggleHint?: string;
}): React.JSX.Element | null {
	const items = parseTodoItems(markdown);
	const hint = toggleHint ? ` [${toggleHint} ${compact ? 'expand' : 'compact'}]` : '';

	if (items.length === 0) {
		return null;
	}

	const done = items.filter((i) => i.checked).length;
	const total = items.length;

	if (compact) {
		return (
			<Box>
				<Text color="yellow" bold>
					{'☑ '}
				</Text>
				<Text dimColor>
					Todos: {done}/{total} done
				</Text>
				<Text dimColor>{hint}</Text>
			</Box>
		);
	}

	return (
		<Box flexDirection="column" borderStyle="round" borderColor="yellow" paddingX={1} marginTop={1}>
			<Box>
				<Text color="yellow" bold>
					{'☑ '}
				</Text>
				<Text bold>
					Todo List{' '}
				</Text>
				<Text dimColor>
					({done}/{total})
				</Text>
				<Text dimColor>{hint}</Text>
			</Box>
			{items.map((item, i) => (
				<Box key={i}>
					<Text color={item.checked ? 'green' : 'white'}>
						{item.checked ? '  ☑ ' : '  ☐ '}
					</Text>
					<Text
						color={item.checked ? 'green' : undefined}
						dimColor={item.checked}
					>
						{item.text}
					</Text>
				</Box>
			))}
		</Box>
	);
}

export const TodoPanel = React.memo(TodoPanelInner);

export {parseTodoItems};
