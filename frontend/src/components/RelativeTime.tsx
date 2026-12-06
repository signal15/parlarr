import { displayDate } from '../lib/dates';
import { useUiSettings } from '../lib/uiSettings';

/** A timestamp per the `ui` date settings; the absolute long form is in the title (03-ui.md §4.2). */
export function RelativeTime({ value }: { value: string | number | Date }) {
  const ui = useUiSettings();
  const date = value instanceof Date ? value : new Date(value);
  const { text, title } = displayDate(date, ui);
  return (
    <time dateTime={date.toISOString()} title={title}>
      {text}
    </time>
  );
}
