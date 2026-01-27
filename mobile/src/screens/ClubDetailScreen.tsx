import React from 'react';
import {View, Text, StyleSheet} from 'react-native';
import type {NativeStackScreenProps} from '@react-navigation/native-stack';
import type {MainStackParamList} from '../navigation/types';

type Props = NativeStackScreenProps<MainStackParamList, 'ClubDetail'>;

export function ClubDetailScreen({route}: Props): React.JSX.Element {
  const {clubId} = route.params;

  return (
    <View style={styles.container}>
      <Text style={styles.title}>Club Detail</Text>
      <Text style={styles.subtitle}>Club ID: {clubId}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
    justifyContent: 'center',
    alignItems: 'center',
    backgroundColor: '#fff',
  },
  title: {
    fontSize: 24,
    fontWeight: 'bold',
    marginBottom: 8,
  },
  subtitle: {
    fontSize: 16,
    color: '#666',
  },
});
