/**
 * Navigation types for the app.
 */

export type RootStackParamList = {
  Auth: undefined;
  Main: undefined;
};

export type AuthStackParamList = {
  Login: undefined;
  Register: undefined;
};

export type MainStackParamList = {
  ClubsList: undefined;
  ClubDetail: {clubId: string};
};
