import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import test from 'node:test';

test('login UI has no prefilled development credentials', async () => {
  const source = await readFile(new URL('../src/main.tsx', import.meta.url), 'utf8');
  assert.doesNotMatch(source, /useState\(['"]admin['"]\)/);
  assert.doesNotMatch(source, /useState\(['"]Admin123!['"]\)/);
  assert.match(source, /autoComplete="username"/);
  assert.match(source, /autoComplete="current-password"/);
});

test('customer account exposes the address book workflow', async () => {
  const shop = await readFile(new URL('../src/components/Shop.tsx', import.meta.url), 'utf8');
  const addressBook = await readFile(new URL('../src/components/AddressBook.tsx', import.meta.url), 'utf8');
  assert.match(shop, /AddressBook/);
  assert.match(addressBook, /\/shop\/addresses\//);
  assert.match(addressBook, /\/shop\/addresses\/\$\{editing\}/);
  assert.match(addressBook, /Delete/);
  assert.match(addressBook, /is_default/);
});

test('cart lifecycle uses persistent guest storage and authenticated cart APIs', async () => {
  const api = await readFile(new URL('../src/lib/api.ts', import.meta.url), 'utf8');
  const shop = await readFile(new URL('../src/components/Shop.tsx', import.meta.url), 'utf8');
  const cart = await readFile(new URL('../src/components/CustomerPages.tsx', import.meta.url), 'utf8');
  assert.match(api, /grocerypilot\.guest-cart/);
  assert.match(api, /mergeGuestCart/);
  assert.match(shop, /\/shop\/cart\//);
  assert.match(shop, /\/shop\/cart\/items/);
  assert.match(cart, /Loading your cart/);
  assert.match(cart, /We couldn’t load your cart/);
  assert.match(cart, /Retry/);
});

test('customer portal menu exposes every required route and logout', async () => {
  const pages = await readFile(new URL('../src/components/CustomerPages.tsx', import.meta.url), 'utf8');
  const shop = await readFile(new URL('../src/components/Shop.tsx', import.meta.url), 'utf8');
  for (const route of ['/account?tab=profile', '/account?tab=orders', '/wishlist', '/account?tab=coupons', '/account?tab=notifications']) {
    assert.match(pages + shop, new RegExp(route.replace(/[?]/g, '\\?')));
  }
  assert.match(pages, /clearAuth\(\)/);
  assert.match(shop, /clearAuth\(\)/);
});
