import { useTranslation } from 'react-i18next';
import classes from '../settings.module.css';
import type { TabExtensionProps } from '../extension';

/** Invented sample title for the naming preview (D18: never a real film). */
const SAMPLE = { base: 'Invented Film (2021)', lang: 'fr', lang3: 'fre', native: 'en' };

/** Output file name for a pattern (01-architecture.md §5 variables). */
export function exampleName(pattern: string, layout = 'inline'): string {
  return pattern.replace(/\{(base|lang|lang3|layout|native)\}/g, (_, key: string) => (key === 'layout' ? layout : SAMPLE[key as keyof typeof SAMPLE]));
}

/** Live example of the file name patterns of `media_management` (03-ui.md §5.11). */
export function After({ values }: TabExtensionProps) {
  const { t } = useTranslation();
  const media = values.media_management;
  if (!media) return null;
  const single = typeof media.filePattern === 'string' ? media.filePattern : '';
  const both = typeof media.bothLayoutsPattern === 'string' ? media.bothLayoutsPattern : '';
  return (
    <fieldset className={`${classes.group} ${classes.section}`} data-testid="naming-preview">
      <legend>{t('settings:naming.title')}</legend>
      <dl className={classes.readOnly}>
        <dt>{t('settings:naming.single')}</dt>
        <dd>{single ? exampleName(single) : '–'}</dd>
        <dt>{t('settings:naming.both')}</dt>
        <dd style={{ whiteSpace: 'pre-line' }}>{both ? `${exampleName(both, 'inline')}\n${exampleName(both, 'column')}` : '–'}</dd>
      </dl>
      <div className={classes.help}>{t('settings:naming.help')}</div>
    </fieldset>
  );
}
