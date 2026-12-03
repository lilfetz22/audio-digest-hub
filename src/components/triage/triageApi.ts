import { supabase } from '@/integrations/supabase/client';
import type { Tables } from '@/integrations/supabase/types';
import type { FocusTag } from './focusTags';

export interface PaperCard {
  hook: string;
  focus_tags: FocusTag[];
  problem: string;
  mechanism: string;
  tradeoffs: {
    latency_cost: string;
    failure_modes: string;
    data_requirements: string;
  };
  so_what: string;
  exec_takeaway: string;
  hype_check: string;
}

export interface Paper {
  url: string;
  title: string;
  abstract: string;
  score: number;
  tier: 'deep_dive' | 'summary';
  source: 'arxiv' | 'huggingface';
  clicked: boolean;
  hook?: string;
  focus_tags?: FocusTag[];
  card?: PaperCard;
}

export type TriageStatus = 'learn' | 'later' | 'skip';
export type TriageRow = Tables<'paper_triage'>;
export type ThemeRow = Tables<'research_themes'>;

export interface NoteFields {
  note_problem: string;
  note_mechanism: string;
  note_so_what: string;
  teach_exec: string;
  teach_technical: string;
}

export const paperTags = (p: Paper): string[] =>
  p.card?.focus_tags ?? p.focus_tags ?? [];

export const paperHook = (p: Paper): string | undefined => p.card?.hook ?? p.hook;

export const fetchTriage = async (date: string): Promise<TriageRow[]> => {
  const { data, error } = await supabase
    .from('paper_triage')
    .select('*')
    .eq('paper_date', date);
  if (error) throw error;
  return data ?? [];
};

export const fetchLaterQueue = async (): Promise<TriageRow[]> => {
  const { data, error } = await supabase
    .from('paper_triage')
    .select('*')
    .or('status.eq.later,and(status.eq.learn,learned_at.is.null)')
    .order('paper_date', { ascending: false });
  if (error) throw error;
  return data ?? [];
};

export const fetchLearned = async (): Promise<TriageRow[]> => {
  const { data, error } = await supabase
    .from('paper_triage')
    .select('*')
    .not('learned_at', 'is', null)
    .order('learned_at', { ascending: false })
    .limit(50);
  if (error) throw error;
  return data ?? [];
};

export const upsertTriage = async (
  userId: string,
  paper: Paper,
  date: string,
  status: TriageStatus
): Promise<TriageRow> => {
  // A paper URL can reappear on a later day. If the user already has a row for
  // it, only change its status so the original day keeps its date and progress.
  const { data: existing, error: lookupError } = await supabase
    .from('paper_triage')
    .select('id')
    .eq('user_id', userId)
    .eq('paper_url', paper.url)
    .maybeSingle();
  if (lookupError) throw lookupError;
  if (existing) {
    const { data, error } = await supabase
      .from('paper_triage')
      .update({ status, updated_at: new Date().toISOString() })
      .eq('id', existing.id)
      .select()
      .single();
    if (error) throw error;
    return data;
  }

  const { data, error } = await supabase
    .from('paper_triage')
    .upsert(
      {
        user_id: userId,
        paper_url: paper.url,
        paper_date: date,
        title: paper.title,
        tier: paper.tier,
        focus_tags: paperTags(paper),
        status,
        updated_at: new Date().toISOString(),
      },
      { onConflict: 'user_id,paper_url' }
    )
    .select()
    .single();
  if (error) throw error;
  return data;
};

// PostgREST reports success when an UPDATE matches no rows (row deleted in
// another tab, or hidden by RLS). Ask for the row back so that case is an error
// instead of a silent no-op.
export const setStatusById = async (id: string, status: TriageStatus): Promise<void> => {
  const { data, error } = await supabase
    .from('paper_triage')
    .update({ status, updated_at: new Date().toISOString() })
    .eq('id', id)
    .select('id');
  if (error) throw error;
  if (!data || data.length === 0) throw new Error('Triage row not found; status not saved');
};

export const saveNotes = async (
  id: string,
  fields: Partial<NoteFields> & { learned_at?: string | null }
): Promise<void> => {
  const { data, error } = await supabase
    .from('paper_triage')
    .update({ ...fields, updated_at: new Date().toISOString() })
    .eq('id', id)
    .select('id');
  if (error) throw error;
  if (!data || data.length === 0) throw new Error('Triage row not found; notes not saved');
};

export const fetchThemes = async (): Promise<ThemeRow[]> => {
  const { data, error } = await supabase
    .from('research_themes')
    .select('*')
    .order('name');
  if (error) throw error;
  return data ?? [];
};

export const createTheme = async (userId: string, name: string): Promise<ThemeRow> => {
  const { data, error } = await supabase
    .from('research_themes')
    .insert({ user_id: userId, name })
    .select()
    .single();
  if (error) throw error;
  return data;
};

export const updateThemeSummary = async (id: string, summary: string): Promise<void> => {
  const { data, error } = await supabase
    .from('research_themes')
    .update({ summary, updated_at: new Date().toISOString() })
    .eq('id', id)
    .select('id');
  if (error) throw error;
  if (!data || data.length === 0) throw new Error('Theme not found; summary not saved');
};

export const deleteTheme = async (id: string): Promise<void> => {
  const { error } = await supabase.from('research_themes').delete().eq('id', id);
  if (error) throw error;
};

export const fetchThemeLinks = async (): Promise<{ triage_id: string; theme_id: string }[]> => {
  const { data, error } = await supabase
    .from('paper_triage_themes')
    .select('triage_id, theme_id');
  if (error) throw error;
  return data ?? [];
};

export const fetchLinksForTriage = async (
  triageId: string
): Promise<{ triage_id: string; theme_id: string }[]> => {
  const { data, error } = await supabase
    .from('paper_triage_themes')
    .select('triage_id, theme_id')
    .eq('triage_id', triageId);
  if (error) throw error;
  return data ?? [];
};

// Insert-or-ignore (ON CONFLICT DO NOTHING). A plain upsert would take the
// DO UPDATE path on a duplicate, and the link table has no UPDATE policy, so
// re-linking an existing pair would raise an RLS error.
export const linkTheme = async (triageId: string, themeId: string): Promise<void> => {
  const { error } = await supabase
    .from('paper_triage_themes')
    .upsert(
      { triage_id: triageId, theme_id: themeId },
      { onConflict: 'triage_id,theme_id', ignoreDuplicates: true }
    );
  if (error) throw error;
};

export const unlinkTheme = async (triageId: string, themeId: string): Promise<void> => {
  const { error } = await supabase
    .from('paper_triage_themes')
    .delete()
    .eq('triage_id', triageId)
    .eq('theme_id', themeId);
  if (error) throw error;
};

export const fetchTriageByIds = async (ids: string[]): Promise<TriageRow[]> => {
  if (ids.length === 0) return [];
  const { data, error } = await supabase.from('paper_triage').select('*').in('id', ids);
  if (error) throw error;
  return data ?? [];
};
