/**
 * Secure token storage using react-native-keychain
 */

import * as Keychain from 'react-native-keychain';

const SERVICE_NAME = 'com.pagegoblin.tokens';

export interface Tokens {
  access: string;
  refresh: string;
}

export async function getTokens(): Promise<Tokens | null> {
  try {
    const credentials = await Keychain.getGenericPassword({service: SERVICE_NAME});
    if (credentials) {
      return JSON.parse(credentials.password) as Tokens;
    }
    return null;
  } catch {
    return null;
  }
}

export async function setTokens(tokens: Tokens): Promise<void> {
  await Keychain.setGenericPassword('tokens', JSON.stringify(tokens), {
    service: SERVICE_NAME,
  });
}

export async function clearTokens(): Promise<void> {
  await Keychain.resetGenericPassword({service: SERVICE_NAME});
}
