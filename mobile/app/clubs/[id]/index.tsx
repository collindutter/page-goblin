/**
 * Book club detail screen showing club info, members, and polls.
 */

import { useCallback, useState } from "react";
import {
  View,
  Text,
  FlatList,
  TouchableOpacity,
  StyleSheet,
  ActivityIndicator,
  RefreshControl,
} from "react-native";
import { router, useLocalSearchParams, useFocusEffect } from "expo-router";
import { api } from "../../../lib/api";
import type { BookClubDetail, BookClubMember, Poll } from "../../../lib/types";

export default function BookClubDetailScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const [club, setClub] = useState<BookClubDetail | null>(null);
  const [members, setMembers] = useState<BookClubMember[]>([]);
  const [polls, setPolls] = useState<Poll[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState("");
  const [activeTab, setActiveTab] = useState<"polls" | "members">("polls");

  const loadData = useCallback(async () => {
    if (!id) return;

    try {
      const [clubData, membersData, pollsData] = await Promise.all([
        api.getBookClub(id),
        api.getBookClubMembers(id),
        api.getPolls(id),
      ]);
      setClub(clubData);
      setMembers(membersData);
      setPolls(pollsData);
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load club");
    } finally {
      setIsLoading(false);
      setRefreshing(false);
    }
  }, [id]);

  useFocusEffect(
    useCallback(() => {
      loadData();
    }, [loadData])
  );

  const onRefresh = () => {
    setRefreshing(true);
    loadData();
  };

  if (isLoading) {
    return (
      <View style={styles.center}>
        <ActivityIndicator size="large" color="#6366f1" />
      </View>
    );
  }

  if (error || !club) {
    return (
      <View style={styles.center}>
        <Text style={styles.errorText}>{error || "Club not found"}</Text>
        <TouchableOpacity style={styles.retryButton} onPress={loadData}>
          <Text style={styles.retryText}>Retry</Text>
        </TouchableOpacity>
      </View>
    );
  }

  const activePolls = polls.filter((p) => p.status === "active");
  const otherPolls = polls.filter((p) => p.status !== "active");

  return (
    <View style={styles.container}>
      {/* Club Header */}
      <View style={styles.header}>
        <Text style={styles.clubName}>{club.name}</Text>
        <View style={styles.codeContainer}>
          <Text style={styles.codeLabel}>Club Code:</Text>
          <Text style={styles.code}>{club.shortcode}</Text>
        </View>
      </View>

      {/* Tab Selector */}
      <View style={styles.tabs}>
        <TouchableOpacity
          style={[styles.tab, activeTab === "polls" && styles.tabActive]}
          onPress={() => setActiveTab("polls")}
        >
          <Text
            style={[styles.tabText, activeTab === "polls" && styles.tabTextActive]}
          >
            Polls ({polls.length})
          </Text>
        </TouchableOpacity>
        <TouchableOpacity
          style={[styles.tab, activeTab === "members" && styles.tabActive]}
          onPress={() => setActiveTab("members")}
        >
          <Text
            style={[styles.tabText, activeTab === "members" && styles.tabTextActive]}
          >
            Members ({members.length})
          </Text>
        </TouchableOpacity>
      </View>

      {/* Content */}
      {activeTab === "polls" ? (
        <FlatList
          data={[...activePolls, ...otherPolls]}
          keyExtractor={(item) => item.id}
          contentContainerStyle={styles.list}
          refreshControl={
            <RefreshControl refreshing={refreshing} onRefresh={onRefresh} />
          }
          ListEmptyComponent={
            <View style={styles.emptyContainer}>
              <Text style={styles.emptyText}>No polls yet</Text>
            </View>
          }
          renderItem={({ item }) => (
            <TouchableOpacity
              style={styles.pollCard}
              onPress={() => router.push(`/clubs/${id}/polls/${item.id}`)}
            >
              <View style={styles.pollInfo}>
                <Text style={styles.pollTitle}>{item.title || "Untitled Poll"}</Text>
                <View style={styles.pollMeta}>
                  <StatusBadge status={item.status} />
                  <Text style={styles.pollType}>{item.voting_type}</Text>
                </View>
              </View>
              <Text style={styles.chevron}>›</Text>
            </TouchableOpacity>
          )}
        />
      ) : (
        <FlatList
          data={members}
          keyExtractor={(item) => item.id}
          contentContainerStyle={styles.list}
          refreshControl={
            <RefreshControl refreshing={refreshing} onRefresh={onRefresh} />
          }
          renderItem={({ item }) => (
            <View style={styles.memberCard}>
              <View style={styles.memberAvatar}>
                <Text style={styles.memberAvatarText}>
                  {item.first_name?.[0] || item.username[0]}
                </Text>
              </View>
              <View style={styles.memberInfo}>
                <Text style={styles.memberName}>
                  {item.first_name} {item.last_name}
                </Text>
                <Text style={styles.memberUsername}>@{item.username}</Text>
              </View>
              {item.role && (
                <View style={styles.roleBadge}>
                  <Text style={styles.roleText}>{item.role}</Text>
                </View>
              )}
            </View>
          )}
        />
      )}
    </View>
  );
}

function StatusBadge({ status }: { status: Poll["status"] }) {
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
  center: {
    flex: 1,
    justifyContent: "center",
    alignItems: "center",
    backgroundColor: "#f8fafc",
  },
  header: {
    backgroundColor: "#fff",
    padding: 16,
    borderBottomWidth: 1,
    borderBottomColor: "#e2e8f0",
  },
  clubName: {
    fontSize: 24,
    fontWeight: "bold",
    color: "#1e293b",
    marginBottom: 8,
  },
  codeContainer: {
    flexDirection: "row",
    alignItems: "center",
  },
  codeLabel: {
    fontSize: 14,
    color: "#64748b",
    marginRight: 8,
  },
  code: {
    fontSize: 14,
    fontWeight: "600",
    color: "#6366f1",
    backgroundColor: "#eef2ff",
    paddingHorizontal: 8,
    paddingVertical: 4,
    borderRadius: 4,
    letterSpacing: 1,
  },
  tabs: {
    flexDirection: "row",
    backgroundColor: "#fff",
    borderBottomWidth: 1,
    borderBottomColor: "#e2e8f0",
  },
  tab: {
    flex: 1,
    paddingVertical: 12,
    alignItems: "center",
  },
  tabActive: {
    borderBottomWidth: 2,
    borderBottomColor: "#6366f1",
  },
  tabText: {
    fontSize: 14,
    color: "#64748b",
  },
  tabTextActive: {
    color: "#6366f1",
    fontWeight: "600",
  },
  list: {
    padding: 16,
  },
  emptyContainer: {
    alignItems: "center",
    paddingVertical: 32,
  },
  emptyText: {
    fontSize: 16,
    color: "#64748b",
  },
  pollCard: {
    backgroundColor: "#fff",
    borderRadius: 12,
    padding: 16,
    marginBottom: 12,
    flexDirection: "row",
    alignItems: "center",
    shadowColor: "#000",
    shadowOffset: { width: 0, height: 1 },
    shadowOpacity: 0.05,
    shadowRadius: 2,
    elevation: 2,
  },
  pollInfo: {
    flex: 1,
  },
  pollTitle: {
    fontSize: 16,
    fontWeight: "600",
    color: "#1e293b",
    marginBottom: 8,
  },
  pollMeta: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
  },
  pollType: {
    fontSize: 12,
    color: "#64748b",
    textTransform: "capitalize",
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
  chevron: {
    fontSize: 24,
    color: "#94a3b8",
  },
  memberCard: {
    backgroundColor: "#fff",
    borderRadius: 12,
    padding: 12,
    marginBottom: 8,
    flexDirection: "row",
    alignItems: "center",
    shadowColor: "#000",
    shadowOffset: { width: 0, height: 1 },
    shadowOpacity: 0.05,
    shadowRadius: 2,
    elevation: 2,
  },
  memberAvatar: {
    width: 40,
    height: 40,
    borderRadius: 20,
    backgroundColor: "#6366f1",
    justifyContent: "center",
    alignItems: "center",
    marginRight: 12,
  },
  memberAvatarText: {
    fontSize: 16,
    fontWeight: "bold",
    color: "#fff",
    textTransform: "uppercase",
  },
  memberInfo: {
    flex: 1,
  },
  memberName: {
    fontSize: 14,
    fontWeight: "600",
    color: "#1e293b",
  },
  memberUsername: {
    fontSize: 12,
    color: "#64748b",
  },
  roleBadge: {
    backgroundColor: "#eef2ff",
    paddingHorizontal: 8,
    paddingVertical: 4,
    borderRadius: 4,
  },
  roleText: {
    fontSize: 12,
    color: "#6366f1",
    fontWeight: "500",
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
