import React, {useEffect, useState, useCallback} from 'react';
import {
  View,
  Text,
  StyleSheet,
  ScrollView,
  RefreshControl,
  ActivityIndicator,
  TouchableOpacity,
} from 'react-native';
import type {NativeStackScreenProps} from '@react-navigation/native-stack';
import type {MainStackParamList} from '../navigation/types';
import {getBookClub, BookClubDetail, Membership} from '../api';

type Props = NativeStackScreenProps<MainStackParamList, 'ClubDetail'>;

export function ClubDetailScreen({route}: Props): React.JSX.Element {
  const {clubId} = route.params;
  const [club, setClub] = useState<BookClubDetail | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const fetchClub = useCallback(async () => {
    try {
      setError(null);
      const data = await getBookClub(clubId);
      setClub(data);
    } catch (err) {
      setError('Failed to load book club');
      console.error('Failed to fetch club:', err);
    }
  }, [clubId]);

  useEffect(() => {
    const loadClub = async () => {
      setIsLoading(true);
      await fetchClub();
      setIsLoading(false);
    };
    loadClub();
  }, [fetchClub]);

  const onRefresh = async () => {
    setIsRefreshing(true);
    await fetchClub();
    setIsRefreshing(false);
  };

  const getRoleLabel = (role: Membership['role']) => {
    switch (role) {
      case 'owner':
        return 'Owner';
      case 'admin':
        return 'Admin';
      default:
        return 'Member';
    }
  };

  const getMemberName = (membership: Membership) => {
    const {user} = membership;
    if (user.first_name || user.last_name) {
      return `${user.first_name} ${user.last_name}`.trim();
    }
    return user.email;
  };

  if (isLoading) {
    return (
      <View style={styles.centered}>
        <ActivityIndicator size="large" color="#4f46e5" />
      </View>
    );
  }

  if (error || !club) {
    return (
      <View style={styles.centered}>
        <Text style={styles.errorText}>{error || 'Club not found'}</Text>
        <TouchableOpacity style={styles.retryButton} onPress={fetchClub}>
          <Text style={styles.retryText}>Retry</Text>
        </TouchableOpacity>
      </View>
    );
  }

  return (
    <ScrollView
      style={styles.container}
      contentContainerStyle={styles.contentContainer}
      refreshControl={
        <RefreshControl
          refreshing={isRefreshing}
          onRefresh={onRefresh}
          tintColor="#4f46e5"
        />
      }>
      {/* Club Header */}
      <View style={styles.header}>
        <Text style={styles.clubName}>{club.name}</Text>
        {club.description ? (
          <Text style={styles.description}>{club.description}</Text>
        ) : null}
      </View>

      {/* Current Book Section */}
      {club.current_book && (
        <View style={styles.section}>
          <Text style={styles.sectionTitle}>Currently Reading</Text>
          <View style={styles.bookCard}>
            <Text style={styles.bookTitle}>{club.current_book.title}</Text>
            <Text style={styles.bookAuthor}>by {club.current_book.author}</Text>
          </View>
        </View>
      )}

      {/* Members Section */}
      <View style={styles.section}>
        <Text style={styles.sectionTitle}>
          Members ({club.memberships.length})
        </Text>
        <View style={styles.membersList}>
          {club.memberships.map(membership => (
            <View key={membership.user.id} style={styles.memberCard}>
              <View style={styles.memberInfo}>
                <Text style={styles.memberName}>{getMemberName(membership)}</Text>
                {membership.role !== 'member' && (
                  <View style={styles.roleBadge}>
                    <Text style={styles.roleText}>
                      {getRoleLabel(membership.role)}
                    </Text>
                  </View>
                )}
              </View>
              <Text style={styles.memberEmail}>{membership.user.email}</Text>
            </View>
          ))}
        </View>
      </View>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
    backgroundColor: '#f5f5f5',
  },
  contentContainer: {
    padding: 16,
    gap: 16,
  },
  centered: {
    flex: 1,
    justifyContent: 'center',
    alignItems: 'center',
    backgroundColor: '#f5f5f5',
    paddingHorizontal: 24,
  },
  header: {
    backgroundColor: '#fff',
    borderRadius: 12,
    padding: 20,
    shadowColor: '#000',
    shadowOffset: {width: 0, height: 1},
    shadowOpacity: 0.05,
    shadowRadius: 2,
    elevation: 2,
  },
  clubName: {
    fontSize: 28,
    fontWeight: 'bold',
    color: '#1a1a1a',
    marginBottom: 8,
  },
  description: {
    fontSize: 16,
    color: '#666',
    lineHeight: 24,
  },
  section: {
    gap: 12,
  },
  sectionTitle: {
    fontSize: 18,
    fontWeight: '600',
    color: '#1a1a1a',
    paddingHorizontal: 4,
  },
  bookCard: {
    backgroundColor: '#fff',
    borderRadius: 12,
    padding: 16,
    shadowColor: '#000',
    shadowOffset: {width: 0, height: 1},
    shadowOpacity: 0.05,
    shadowRadius: 2,
    elevation: 2,
  },
  bookTitle: {
    fontSize: 18,
    fontWeight: '600',
    color: '#1a1a1a',
    marginBottom: 4,
  },
  bookAuthor: {
    fontSize: 14,
    color: '#666',
  },
  membersList: {
    gap: 8,
  },
  memberCard: {
    backgroundColor: '#fff',
    borderRadius: 12,
    padding: 16,
    shadowColor: '#000',
    shadowOffset: {width: 0, height: 1},
    shadowOpacity: 0.05,
    shadowRadius: 2,
    elevation: 2,
  },
  memberInfo: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    marginBottom: 4,
  },
  memberName: {
    fontSize: 16,
    fontWeight: '500',
    color: '#1a1a1a',
  },
  memberEmail: {
    fontSize: 14,
    color: '#666',
  },
  roleBadge: {
    backgroundColor: '#4f46e5',
    paddingHorizontal: 8,
    paddingVertical: 2,
    borderRadius: 4,
  },
  roleText: {
    fontSize: 12,
    fontWeight: '500',
    color: '#fff',
  },
  errorText: {
    fontSize: 16,
    color: '#ef4444',
    textAlign: 'center',
    marginBottom: 16,
  },
  retryButton: {
    backgroundColor: '#4f46e5',
    paddingHorizontal: 24,
    paddingVertical: 12,
    borderRadius: 8,
  },
  retryText: {
    color: '#fff',
    fontSize: 16,
    fontWeight: '500',
  },
});
