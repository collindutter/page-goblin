/**
 * Root layout with authentication provider and navigation setup.
 */

import { Stack } from "expo-router";
import { StatusBar } from "expo-status-bar";
import { AuthProvider } from "../lib/auth";

export default function RootLayout() {
  return (
    <AuthProvider>
      <StatusBar style="auto" />
      <Stack>
        <Stack.Screen name="login" options={{ headerShown: false }} />
        <Stack.Screen name="(tabs)" options={{ headerShown: false }} />
        <Stack.Screen
          name="clubs/[id]"
          options={{ title: "Book Club", headerBackTitle: "Back" }}
        />
        <Stack.Screen
          name="clubs/[id]/polls/[pollId]"
          options={{ title: "Poll", headerBackTitle: "Back" }}
        />
        <Stack.Screen
          name="join"
          options={{ title: "Join Club", presentation: "modal" }}
        />
      </Stack>
    </AuthProvider>
  );
}
