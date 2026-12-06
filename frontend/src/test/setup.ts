import '@testing-library/jest-dom/vitest';
import { cleanup } from '@testing-library/react';
import { afterEach } from 'vitest';
import '../i18n';
import { resetSession } from '../api/client';

// Browser APIs jsdom lacks that Mantine uses.
window.matchMedia = (query: string) =>
  ({
    matches: false,
    media: query,
    onchange: null,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
    addListener: () => undefined,
    removeListener: () => undefined,
    dispatchEvent: () => false,
  }) as MediaQueryList;

window.ResizeObserver = class {
  observe() {}
  unobserve() {}
  disconnect() {}
};
Element.prototype.scrollIntoView = () => undefined;

// index.html always has a <base href> (rewritten by the backend to the URL base).
const base = document.createElement('base');
base.href = '/';
document.head.append(base);

afterEach(() => {
  base.href = '/';
  cleanup();
  localStorage.clear();
  resetSession();
});
