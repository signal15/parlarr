import js from '@eslint/js';
import { defineConfig, globalIgnores } from 'eslint/config';
import reactHooks from 'eslint-plugin-react-hooks';
import tseslint from 'typescript-eslint';

// Props whose string value is shown to users (or read by screen readers).
const VISIBLE_PROPS = new Set([
  'alt',
  'aria-description',
  'aria-label',
  'aria-placeholder',
  'aria-roledescription',
  'aria-valuetext',
  'description',
  'error',
  'label',
  'message',
  'placeholder',
  'title',
]);
const HAS_LETTER = /\p{L}/u;

/**
 * 03-ui.md §10: every visible string comes from i18next. Flags JSX text, string literals rendered
 * as JSX children and literal values of the props above when they contain a letter.
 */
const noLiteralStrings = {
  meta: {
    type: 'problem',
    messages: { literal: 'Visible text must come from i18n: use t("<namespace>:<key>").' },
    schema: [],
  },
  create(context) {
    const report = (node) => context.report({ node, messageId: 'literal' });
    const isText = (node) =>
      node?.type === 'Literal' && typeof node.value === 'string' && HAS_LETTER.test(node.value);
    return {
      JSXText(node) {
        if (HAS_LETTER.test(node.value)) report(node);
      },
      JSXExpressionContainer(node) {
        if (node.parent.type !== 'JSXAttribute' && isText(node.expression)) report(node);
        if (node.expression.type === 'TemplateLiteral' && node.parent.type !== 'JSXAttribute') {
          if (node.expression.quasis.some((q) => HAS_LETTER.test(q.value.cooked ?? ''))) report(node);
        }
      },
      JSXAttribute(node) {
        if (node.name.type !== 'JSXIdentifier' || !VISIBLE_PROPS.has(node.name.name)) return;
        const value = node.value?.type === 'JSXExpressionContainer' ? node.value.expression : node.value;
        if (isText(value)) report(node);
      },
    };
  },
};

export const parlarrPlugin = { rules: { 'no-literal-strings': noLiteralStrings } };

export default defineConfig([
  globalIgnores(['dist', 'coverage', 'src/api/schema.d.ts']),
  js.configs.recommended,
  tseslint.configs.strict,
  reactHooks.configs.flat['recommended-latest'],
  {
    files: ['src/**/*.tsx'],
    ignores: ['src/**/*.test.tsx', 'src/test/**'],
    plugins: { parlarr: parlarrPlugin },
    rules: { 'parlarr/no-literal-strings': 'error' },
  },
]);
