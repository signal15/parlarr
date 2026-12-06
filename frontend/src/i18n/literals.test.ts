import { ESLint } from 'eslint';
import { describe, expect, it } from 'vitest';

// Acceptance 6: hard-coded visible English outside the locale files fails `pnpm lint`.
const eslint = new ESLint();

async function literalErrors(code: string): Promise<number> {
  const [result] = await eslint.lintText(code, { filePath: 'src/features/example/Example.tsx' });
  return result.messages.filter((m) => m.ruleId === 'parlarr/no-literal-strings').length;
}

describe('parlarr/no-literal-strings', () => {
  it('flags JSX text, string children and visible props', async () => {
    expect(await literalErrors('export const A = () => <p>Hello world</p>;')).toBe(1);
    expect(await literalErrors("export const B = () => <p>{'Queued'}</p>;")).toBe(1);
    expect(await literalErrors('export const C = () => <button aria-label="Close" />;')).toBe(1);
    expect(await literalErrors("export const D = () => <input placeholder={'Search'} />;")).toBe(1);
    expect(await literalErrors('export const E = (n: number) => <p>{`${n} jobs`}</p>;')).toBe(1);
  });

  it('accepts i18n keys, punctuation and non-visible props', async () => {
    const code = `
      import { useTranslation } from 'react-i18next';
      export function F() {
        const { t } = useTranslation();
        return <p className="x" data-testid="y" title={t('common:actions.save')}>{t('common:actions.save')} · / {42}</p>;
      }`;
    expect(await literalErrors(code)).toBe(0);
  });
});
