/**
 * `POST /settings/translation/models` answers with invented model IDs (no app imports, so the e2e
 * package can use this file): Anthropic newest first with one deprecated and one retired model, and
 * a local OpenAI-compatible server.
 */
export function modelList(provider: string) {
  if (provider === 'openai_compatible') {
    return { provider, local: true, models: [{ id: 'local-reviewer-8b' }, { id: 'local-translator-8b' }] };
  }
  const models = [
    { id: 'claude-sonnet-example', displayName: 'Claude Sonnet Example', lifecycle: 'active', line: 'sonnet' },
    { id: 'claude-haiku-example', displayName: 'Claude Haiku Example', lifecycle: 'active', line: 'haiku' },
    { id: 'claude-sonnet-older', displayName: 'Claude Sonnet Older', lifecycle: 'deprecated', retiresAt: '2027-03-01T00:00:00Z', line: 'sonnet' },
    { id: 'claude-sonnet-oldest', displayName: 'Claude Sonnet Oldest', lifecycle: 'retired', line: 'sonnet' },
  ];
  return { provider, local: false, models };
}
