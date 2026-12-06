import { useSearchParams } from 'react-router';

/**
 * `?job=<id>` opens the job drawer on any page (03-ui.md §2, §4.4, D-U4). Returns the id (null when
 * absent or not a positive integer) and a setter that keeps every other query parameter.
 */
export function useJobParam(): [number | null, (id: number | null) => void] {
  const [params, setParams] = useSearchParams();
  const raw = params.get('job');
  const id = raw !== null && /^[1-9]\d*$/.test(raw) ? Number(raw) : null;
  const setId = (next: number | null) =>
    setParams((current) => {
      const updated = new URLSearchParams(current);
      if (next === null) updated.delete('job');
      else updated.set('job', String(next));
      return updated;
    });
  return [id, setId];
}
