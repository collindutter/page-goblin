/**
 * Book Clubs API endpoints
 */

import {apiClient} from './client';

export interface BookSummary {
  id: string;
  title: string;
  author: string;
  cover_url: string | null;
}

export interface BookClubListItem {
  id: string;
  name: string;
  member_count: number;
  current_book: BookSummary | null;
}

export interface Member {
  id: string;
  email: string;
  first_name: string;
  last_name: string;
}

export interface Membership {
  user: Member;
  role: 'owner' | 'admin' | 'member';
  joined_at: string;
}

export interface BookClubDetail {
  id: string;
  name: string;
  description: string;
  current_book: BookSummary | null;
  memberships: Membership[];
}

export async function getBookClubs(): Promise<BookClubListItem[]> {
  const response = await apiClient.get<BookClubListItem[]>('/book-clubs/');
  return response.data;
}

export async function getBookClub(id: string): Promise<BookClubDetail> {
  const response = await apiClient.get<BookClubDetail>(`/book-clubs/${id}/`);
  return response.data;
}
