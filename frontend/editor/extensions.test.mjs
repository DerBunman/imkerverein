import { test } from 'node:test';
import assert from 'node:assert/strict';
import { validClubLinkTarget } from './targets.js';

test('copy/paste target allowlist accepts campaign and event UUID links', () => {
  const uuid = '123e4567-e89b-12d3-a456-426614174000';
  assert.equal(validClubLinkTarget(`campaign:${uuid}`), true);
  assert.equal(validClubLinkTarget(`event:${uuid}`), true);
  assert.equal(validClubLinkTarget('campaign:not-a-uuid'), false);
  assert.equal(validClubLinkTarget('event:123e4567-e89b-12d3-a456-42661417400g'), false);
  assert.equal(validClubLinkTarget('page:history'), true);
  assert.equal(validClubLinkTarget(`news:news-${'a'.repeat(24)}`), true);
});
