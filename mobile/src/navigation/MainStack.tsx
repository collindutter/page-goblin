import React from 'react';
import {createNativeStackNavigator} from '@react-navigation/native-stack';
import {ClubsListScreen, ClubDetailScreen} from '../screens';
import type {MainStackParamList} from './types';

const Stack = createNativeStackNavigator<MainStackParamList>();

export function MainStack(): React.JSX.Element {
  return (
    <Stack.Navigator
      screenOptions={{
        headerShown: true,
        headerBackTitleVisible: false,
      }}>
      <Stack.Screen
        name="ClubsList"
        component={ClubsListScreen}
        options={{title: 'My Book Clubs'}}
      />
      <Stack.Screen
        name="ClubDetail"
        component={ClubDetailScreen}
        options={{title: 'Book Club'}}
      />
    </Stack.Navigator>
  );
}
