import assert from 'node:assert/strict';
import { test } from 'node:test';
import Ajv from 'ajv';
import { schemas, passwordValid } from './index.js';

const ajv = new Ajv.default();
const cases: [string, boolean][] = [
  ['Abc12345', true], ['abcdefg1', true], ['a'.repeat(31)+'1', true],
  ['Abc12!@#', true], ['12345678', false], ['abcdefgh', false],
  ['Abc1234', false], ['a'.repeat(32)+'1', false], ['Abc1234\n', false],
  ['Abc1234\t', false], ['Abc1234\u007f', false]
];
for (const name of ['RegisterRequest', 'PasswordChangeRequest', 'RecoveryResetRequest'] as const) {
  test(name+' enforces the shared new-password policy', () => {
    const validate = ajv.compile(schemas[name]);
    for (const [password, expected] of cases) {
      const body = name === 'RegisterRequest' ? {username:'Synthetic_user1', phone:'13800000009', password, accepted_terms_version:'test-v1'}
        : name === 'PasswordChangeRequest' ? {current_password:'legacy-password', new_password:password}
        : {token:'A'.repeat(43), new_password:password};
      assert.equal(passwordValid(password), expected);
      assert.equal(validate(body), expected, JSON.stringify({name,password,errors:validate.errors}));
    }
  });
}
test('login still accepts existing passwords outside the new policy', () => {
  const validate = ajv.compile(schemas.LoginRequest);
  for (const password of ['123456789012', 'a'.repeat(128)]) {
    assert.equal(validate({username:'legacy_user', password}), true);
  }
});
