import { useTranslation } from 'react-i18next';
import type { StepProps } from './frame';
import { SectionForm, SectionStep, useSections } from './sections';

const SPECS = [{ name: 'languages', fields: ['nativeLanguage', 'learningLanguages'] }];

/** Step `languages`: native language and the ordered learning languages (`PUT /settings/languages`). */
export function LanguagesStep(props: StepProps) {
  const { t } = useTranslation();
  const sections = useSections(SPECS);
  const learning = sections.values.languages?.learningLanguages;
  return (
    <SectionStep
      {...props}
      sections={sections}
      // At least one learning language: without one there is nothing to generate.
      extra={() => (Array.isArray(learning) && learning.length > 0 ? {} : { languages: { learningLanguages: t('setup:languages.learningRequired') } })}
    >
      <SectionForm sections={sections} name="languages" />
    </SectionStep>
  );
}
