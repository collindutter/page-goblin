/**
 * Poll detail and voting screen.
 */

import { useCallback, useState } from "react";
import {
  View,
  Text,
  ScrollView,
  TouchableOpacity,
  StyleSheet,
  ActivityIndicator,
  RefreshControl,
  Alert,
} from "react-native";
import { useLocalSearchParams, useFocusEffect } from "expo-router";
import { api } from "../../../../lib/api";
import type { PollDetail, PollOption, Vote } from "../../../../lib/types";

export default function PollDetailScreen() {
  const { id: bookClubId, pollId } = useLocalSearchParams<{
    id: string;
    pollId: string;
  }>();
  const [poll, setPoll] = useState<PollDetail | null>(null);
  const [myVote, setMyVote] = useState<Vote | null>(null);
  const [selectedRanks, setSelectedRanks] = useState<Record<string, number>>({});
  const [isLoading, setIsLoading] = useState(true);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState("");

  const loadData = useCallback(async () => {
    if (!bookClubId || !pollId) return;

    try {
      const [pollData, voteData] = await Promise.all([
        api.getPoll(bookClubId, pollId),
        api.getMyVote(bookClubId, pollId),
      ]);
      setPoll(pollData);
      setMyVote(voteData);

      // Initialize selected ranks from existing vote
      if (voteData) {
        const ranks: Record<string, number> = {};
        voteData.options.forEach((opt) => {
          ranks[opt.option_id] = opt.rank;
        });
        setSelectedRanks(ranks);
      } else {
        setSelectedRanks({});
      }

      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load poll");
    } finally {
      setIsLoading(false);
      setRefreshing(false);
    }
  }, [bookClubId, pollId]);

  useFocusEffect(
    useCallback(() => {
      loadData();
    }, [loadData])
  );

  const onRefresh = () => {
    setRefreshing(true);
    loadData();
  };

  const toggleOption = (optionId: string) => {
    if (poll?.user_has_voted || poll?.status !== "active") return;

    setSelectedRanks((prev) => {
      const newRanks = { ...prev };
      if (newRanks[optionId]) {
        // Remove this option and adjust ranks
        const removedRank = newRanks[optionId];
        delete newRanks[optionId];
        Object.keys(newRanks).forEach((id) => {
          if (newRanks[id] > removedRank) {
            newRanks[id]--;
          }
        });
      } else {
        // Add with next rank
        const maxRank = Math.max(0, ...Object.values(newRanks));
        newRanks[optionId] = maxRank + 1;
      }
      return newRanks;
    });
  };

  const handleSubmitVote = async () => {
    if (!bookClubId || !pollId) return;

    const selectedCount = Object.keys(selectedRanks).length;
    if (selectedCount === 0) {
      Alert.alert("No Selection", "Please select at least one option");
      return;
    }

    setIsSubmitting(true);
    try {
      await api.submitVote(bookClubId, pollId, selectedRanks);
      await loadData();
      Alert.alert("Success", "Your vote has been submitted!");
    } catch (err) {
      Alert.alert("Error", err instanceof Error ? err.message : "Failed to submit vote");
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleDeleteVote = async () => {
    if (!bookClubId || !pollId) return;

    Alert.alert("Delete Vote", "Are you sure you want to remove your vote?", [
      { text: "Cancel", style: "cancel" },
      {
        text: "Delete",
        style: "destructive",
        onPress: async () => {
          setIsSubmitting(true);
          try {
            await api.deleteMyVote(bookClubId, pollId);
            await loadData();
          } catch (err) {
            Alert.alert("Error", err instanceof Error ? err.message : "Failed to delete vote");
          } finally {
            setIsSubmitting(false);
          }
        },
      },
    ]);
  };

  if (isLoading) {
    return (
      <View style={styles.center}>
        <ActivityIndicator size="large" color="#6366f1" />
      </View>
    );
  }

  if (error || !poll) {
    return (
      <View style={styles.center}>
        <Text style={styles.errorText}>{error || "Poll not found"}</Text>
        <TouchableOpacity style={styles.retryButton} onPress={loadData}>
          <Text style={styles.retryText}>Retry</Text>
        </TouchableOpacity>
      </View>
    );
  }

  const isActive = poll.status === "active";
  const canVote = isActive && !poll.user_has_voted;
  const canChangeVote = isActive && poll.user_has_voted;

  return (
    <ScrollView
      style={styles.container}
      contentContainerStyle={styles.content}
      refreshControl={
        <RefreshControl refreshing={refreshing} onRefresh={onRefresh} />
      }
    >
      {/* Poll Header */}
      <View style={styles.header}>
        <Text style={styles.title}>{poll.title || "Untitled Poll"}</Text>
        <View style={styles.metaRow}>
          <StatusBadge status={poll.status} />
          <Text style={styles.votingType}>{poll.voting_type}</Text>
        </View>
        <Text style={styles.owner}>Created by {poll.owned_by_username}</Text>
      </View>

      {/* Instructions */}
      {canVote && (
        <View style={styles.instructions}>
          <Text style={styles.instructionsText}>
            Tap options to rank them. Tap again to remove.
          </Text>
        </View>
      )}

      {/* Options */}
      <View style={styles.options}>
        {poll.options.map((option) => (
          <OptionCard
            key={option.id}
            option={option}
            rank={selectedRanks[option.id]}
            canVote={canVote}
            onPress={() => toggleOption(option.id)}
          />
        ))}
      </View>

      {/* Vote Actions */}
      {canVote && (
        <TouchableOpacity
          style={[styles.submitButton, isSubmitting && styles.buttonDisabled]}
          onPress={handleSubmitVote}
          disabled={isSubmitting}
        >
          {isSubmitting ? (
            <ActivityIndicator color="#fff" />
          ) : (
            <Text style={styles.submitButtonText}>Submit Vote</Text>
          )}
        </TouchableOpacity>
      )}

      {canChangeVote && (
        <View style={styles.votedContainer}>
          <Text style={styles.votedText}>You have voted in this poll</Text>
          <TouchableOpacity
            style={[styles.deleteVoteButton, isSubmitting && styles.buttonDisabled]}
            onPress={handleDeleteVote}
            disabled={isSubmitting}
          >
            <Text style={styles.deleteVoteText}>Remove My Vote</Text>
          </TouchableOpacity>
        </View>
      )}

      {!isActive && (
        <View style={styles.closedContainer}>
          <Text style={styles.closedText}>
            This poll is {poll.status}
          </Text>
        </View>
      )}
    </ScrollView>
  );
}

function OptionCard({
  option,
  rank,
  canVote,
  onPress,
}: {
  option: PollOption;
  rank?: number;
  canVote: boolean;
  onPress: () => void;
}) {
  const isSelected = rank !== undefined;

  return (
    <TouchableOpacity
      style={[
        styles.optionCard,
        isSelected && styles.optionCardSelected,
        !canVote && styles.optionCardDisabled,
      ]}
      onPress={onPress}
      disabled={!canVote}
    >
      {isSelected && (
        <View style={styles.rankBadge}>
          <Text style={styles.rankText}>{rank}</Text>
        </View>
      )}
      <View style={styles.optionContent}>
        <Text style={styles.bookTitle}>{option.book.title}</Text>
        <Text style={styles.bookAuthor}>{option.book.author}</Text>
        {option.vote_count > 0 && (
          <Text style={styles.voteCount}>
            {option.vote_count} {option.vote_count === 1 ? "vote" : "votes"}
          </Text>
        )}
      </View>
    </TouchableOpacity>
  );
}

function StatusBadge({ status }: { status: PollDetail["status"] }) {
  const colors = {
    draft: { bg: "#fef3c7", text: "#92400e" },
    active: { bg: "#dcfce7", text: "#166534" },
    closed: { bg: "#e2e8f0", text: "#475569" },
    cancelled: { bg: "#fee2e2", text: "#991b1b" },
  };

  const color = colors[status];

  return (
    <View style={[styles.statusBadge, { backgroundColor: color.bg }]}>
      <Text style={[styles.statusText, { color: color.text }]}>{status}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
    backgroundColor: "#f8fafc",
  },
  content: {
    padding: 16,
  },
  center: {
    flex: 1,
    justifyContent: "center",
    alignItems: "center",
    backgroundColor: "#f8fafc",
  },
  header: {
    backgroundColor: "#fff",
    borderRadius: 12,
    padding: 16,
    marginBottom: 16,
    shadowColor: "#000",
    shadowOffset: { width: 0, height: 1 },
    shadowOpacity: 0.05,
    shadowRadius: 2,
    elevation: 2,
  },
  title: {
    fontSize: 20,
    fontWeight: "bold",
    color: "#1e293b",
    marginBottom: 8,
  },
  metaRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
    marginBottom: 8,
  },
  votingType: {
    fontSize: 14,
    color: "#64748b",
    textTransform: "capitalize",
  },
  owner: {
    fontSize: 14,
    color: "#94a3b8",
  },
  statusBadge: {
    paddingHorizontal: 8,
    paddingVertical: 4,
    borderRadius: 4,
  },
  statusText: {
    fontSize: 12,
    fontWeight: "500",
    textTransform: "capitalize",
  },
  instructions: {
    backgroundColor: "#eef2ff",
    borderRadius: 8,
    padding: 12,
    marginBottom: 16,
  },
  instructionsText: {
    color: "#4338ca",
    fontSize: 14,
    textAlign: "center",
  },
  options: {
    gap: 12,
  },
  optionCard: {
    backgroundColor: "#fff",
    borderRadius: 12,
    padding: 16,
    flexDirection: "row",
    alignItems: "center",
    borderWidth: 2,
    borderColor: "transparent",
    shadowColor: "#000",
    shadowOffset: { width: 0, height: 1 },
    shadowOpacity: 0.05,
    shadowRadius: 2,
    elevation: 2,
  },
  optionCardSelected: {
    borderColor: "#6366f1",
    backgroundColor: "#faf5ff",
  },
  optionCardDisabled: {
    opacity: 0.8,
  },
  rankBadge: {
    width: 28,
    height: 28,
    borderRadius: 14,
    backgroundColor: "#6366f1",
    justifyContent: "center",
    alignItems: "center",
    marginRight: 12,
  },
  rankText: {
    color: "#fff",
    fontWeight: "bold",
    fontSize: 14,
  },
  optionContent: {
    flex: 1,
  },
  bookTitle: {
    fontSize: 16,
    fontWeight: "600",
    color: "#1e293b",
    marginBottom: 4,
  },
  bookAuthor: {
    fontSize: 14,
    color: "#64748b",
  },
  voteCount: {
    fontSize: 12,
    color: "#94a3b8",
    marginTop: 4,
  },
  submitButton: {
    backgroundColor: "#6366f1",
    borderRadius: 12,
    padding: 16,
    alignItems: "center",
    marginTop: 24,
  },
  buttonDisabled: {
    opacity: 0.6,
  },
  submitButtonText: {
    color: "#fff",
    fontSize: 16,
    fontWeight: "600",
  },
  votedContainer: {
    marginTop: 24,
    alignItems: "center",
  },
  votedText: {
    color: "#166534",
    fontSize: 14,
    marginBottom: 12,
  },
  deleteVoteButton: {
    borderWidth: 1,
    borderColor: "#ef4444",
    borderRadius: 8,
    paddingHorizontal: 16,
    paddingVertical: 10,
  },
  deleteVoteText: {
    color: "#ef4444",
    fontWeight: "600",
  },
  closedContainer: {
    marginTop: 24,
    alignItems: "center",
  },
  closedText: {
    color: "#64748b",
    fontSize: 14,
    textTransform: "capitalize",
  },
  errorText: {
    color: "#ef4444",
    fontSize: 16,
    marginBottom: 16,
  },
  retryButton: {
    paddingHorizontal: 24,
    paddingVertical: 12,
    backgroundColor: "#6366f1",
    borderRadius: 8,
  },
  retryText: {
    color: "#fff",
    fontWeight: "600",
  },
});
