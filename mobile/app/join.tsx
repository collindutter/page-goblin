/**
 * Join club modal - enter shortcode to join an existing club.
 */

import { useState } from "react";
import {
  View,
  Text,
  TextInput,
  TouchableOpacity,
  StyleSheet,
  ActivityIndicator,
  KeyboardAvoidingView,
  Platform,
} from "react-native";
import { router } from "expo-router";
import { api } from "../lib/api";

export default function JoinClubScreen() {
  const [shortcode, setShortcode] = useState("");
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState("");

  const handleJoin = async () => {
    const code = shortcode.trim().toUpperCase();
    if (!code) {
      setError("Please enter a club code");
      return;
    }

    setError("");
    setIsLoading(true);

    try {
      const club = await api.joinBookClub(code);
      router.replace(`/clubs/${club.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to join club");
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <KeyboardAvoidingView
      style={styles.container}
      behavior={Platform.OS === "ios" ? "padding" : "height"}
    >
      <View style={styles.content}>
        <Text style={styles.title}>Join a Book Club</Text>
        <Text style={styles.subtitle}>
          Enter the club's shortcode to join
        </Text>

        <TextInput
          style={styles.input}
          placeholder="CLUB CODE"
          placeholderTextColor="#9ca3af"
          value={shortcode}
          onChangeText={(text) => setShortcode(text.toUpperCase())}
          autoCapitalize="characters"
          autoCorrect={false}
          maxLength={10}
        />

        {error ? <Text style={styles.error}>{error}</Text> : null}

        <TouchableOpacity
          style={[styles.button, isLoading && styles.buttonDisabled]}
          onPress={handleJoin}
          disabled={isLoading}
        >
          {isLoading ? (
            <ActivityIndicator color="#fff" />
          ) : (
            <Text style={styles.buttonText}>Join Club</Text>
          )}
        </TouchableOpacity>

        <TouchableOpacity
          style={styles.cancelButton}
          onPress={() => router.back()}
        >
          <Text style={styles.cancelText}>Cancel</Text>
        </TouchableOpacity>
      </View>
    </KeyboardAvoidingView>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
    backgroundColor: "#f8fafc",
  },
  content: {
    flex: 1,
    justifyContent: "center",
    paddingHorizontal: 24,
  },
  title: {
    fontSize: 24,
    fontWeight: "bold",
    color: "#1e293b",
    textAlign: "center",
    marginBottom: 8,
  },
  subtitle: {
    fontSize: 16,
    color: "#64748b",
    textAlign: "center",
    marginBottom: 32,
  },
  input: {
    backgroundColor: "#fff",
    borderWidth: 1,
    borderColor: "#e2e8f0",
    borderRadius: 12,
    padding: 16,
    fontSize: 24,
    color: "#1e293b",
    textAlign: "center",
    letterSpacing: 4,
    fontWeight: "600",
  },
  button: {
    backgroundColor: "#6366f1",
    borderRadius: 12,
    padding: 16,
    alignItems: "center",
    marginTop: 24,
  },
  buttonDisabled: {
    opacity: 0.6,
  },
  buttonText: {
    color: "#fff",
    fontSize: 16,
    fontWeight: "600",
  },
  cancelButton: {
    padding: 16,
    alignItems: "center",
    marginTop: 8,
  },
  cancelText: {
    color: "#64748b",
    fontSize: 16,
  },
  error: {
    color: "#ef4444",
    fontSize: 14,
    textAlign: "center",
    marginTop: 12,
  },
});
