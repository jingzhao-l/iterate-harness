// Unit tests for the persisted keybinding matcher (run with
// `npm test` → `tsx --test`). These cover the rules the React terminal relies
// on: modifier aliases, exact modifier matching, unmodified keys staying with
// the text input, and reserved/unknown bindings not crashing dispatch.

import assert from 'node:assert/strict';
import {test} from 'node:test';

import {
	actionForKey,
	hintForAction,
	keysForAction,
	matchesBinding,
	parseBinding,
} from './keybindings.js';

const ctrlL = {ctrl: true, meta: false, shift: false};
const plain = {ctrl: false, meta: false, shift: false};

test('parses modifier aliases and named keys', () => {
	assert.deepEqual(parseBinding('cmd+shift+p'), {
		ctrl: false,
		alt: false,
		shift: true,
		meta: true,
		base: 'p',
	});
	assert.deepEqual(parseBinding('option+up'), {
		ctrl: false,
		alt: true,
		shift: false,
		meta: false,
		base: 'up',
	});
	assert.equal(parseBinding('ctrl+p')?.base, 'p');
	assert.equal(parseBinding(''), null);
	assert.equal(parseBinding('ctrl+wat'), null);
});

test('matches ctrl chords and rejects modifier drift', () => {
	assert.equal(matchesBinding('ctrl+l', 'l', ctrlL), true);
	assert.equal(matchesBinding('ctrl+l', 'l', {...ctrlL, shift: true}), false);
	assert.equal(matchesBinding('ctrl+shift+l', 'l', ctrlL), false);
	assert.equal(matchesBinding('ctrl+l', 'k', ctrlL), false);
});

test('treats meta and alt as the same chord', () => {
	assert.equal(matchesBinding('alt+x', 'x', {meta: true}), true);
	assert.equal(matchesBinding('meta+x', 'x', {meta: true}), true);
	assert.equal(matchesBinding('alt+x', 'x', plain), false);
});

test('never claims unmodified printable keys', () => {
	assert.equal(matchesBinding('k', 'k', plain), false);
	assert.equal(matchesBinding('ctrl+k', 'k', plain), false);
});

test('matches named keys without the input field', () => {
	assert.equal(matchesBinding('ctrl+enter', '', {ctrl: true, return: true}), true);
	assert.equal(matchesBinding('escape', '', {escape: true, meta: true}), true);
	assert.equal(matchesBinding('pageup', '', {pageUp: true}), true);
});

test('resolves the first action for a key and lists keys per action', () => {
	const bindings = {'ctrl+l': 'clear', 'meta+l': 'clear', 'ctrl+t': 'tasks'};
	assert.equal(actionForKey(bindings, 'l', ctrlL), 'clear');
	assert.equal(actionForKey(bindings, 't', {ctrl: true}), 'tasks');
	assert.equal(actionForKey(bindings, 'x', plain), null);
	assert.deepEqual(keysForAction(bindings, 'clear'), ['ctrl+l', 'meta+l']);
	assert.equal(hintForAction(bindings, 'tasks'), 'ctrl+t');
	assert.equal(hintForAction(null, 'tasks'), '');
});
