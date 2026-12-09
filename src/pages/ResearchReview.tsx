import React, { useEffect, useState, useCallback } from 'react';
import { useAuth } from '@/hooks/useAuth';
import { Card, CardContent } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { ToastAction } from '@/components/ui/toast';
import { ChevronLeft, ChevronRight, FlaskConical } from 'lucide-react';
import { useToast } from '@/hooks/use-toast';
import { SUPABASE_URL } from '@/integrations/supabase/client';
import DeepDiveCard from '@/components/triage/DeepDiveCard';
import OtherPaperRow from '@/components/triage/OtherPaperRow';
import LearnSession from '@/components/triage/LearnSession';
import LaterQueue from '@/components/triage/LaterQueue';
import ThemesPanel from '@/components/triage/ThemesPanel';
import { ALL_FOCUS_TAGS, tagClass, tagLabel } from '@/components/triage/focusTags';
import {
  fetchLaterQueue,
  fetchLearned,
  fetchThemes,
  fetchTriage,
  fetchTriageByIds,
  paperTags,
  setStatusById,
  upsertTriage,
} from '@/components/triage/triageApi';
import type { Paper, ThemeRow, TriageRow, TriageStatus } from '@/components/triage/triageApi';

interface DayData {
  date: string;
  papers: Paper[];
}

const API_URL = `${SUPABASE_URL}/functions/v1`;

const ResearchReview = () => {
  const { session, user } = useAuth();
  const { toast } = useToast();
  const [papers, setPapers] = useState<Paper[]>([]);
  const [loading, setLoading] = useState(true);
  const [selectedDate, setSelectedDate] = useState(() => {
    const yesterday = new Date();
    yesterday.setDate(yesterday.getDate() - 1);
    return yesterday.toISOString().split('T')[0];
  });
  const [triage, setTriage] = useState<Record<string, TriageRow>>({});
  const [themes, setThemes] = useState<ThemeRow[]>([]);
  const [queue, setQueue] = useState<TriageRow[]>([]);
  const [learned, setLearned] = useState<TriageRow[]>([]);
  const [queueLoading, setQueueLoading] = useState(true);
  const [themeRefresh, setThemeRefresh] = useState(0);
  const [tagFilter, setTagFilter] = useState<string | null>(null);
  const [learnRow, setLearnRow] = useState<TriageRow | null>(null);
  // Set only when the open paper belongs to a day other than the selected one.
  const [learnPaper, setLearnPaper] = useState<Paper | undefined>(undefined);

  const fetchPapers = useCallback(async () => {
    const token = session?.access_token;
    if (!token) {
      setLoading(false);
      return;
    }

    setLoading(true);
    try {
      const response = await fetch(
        `${API_URL}/research-papers?date=${selectedDate}`,
        {
          headers: {
            'Authorization': `Bearer ${token}`,
            'Content-Type': 'application/json',
          },
        }
      );

      if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
      }

      const data: DayData = await response.json();
      setPapers(data.papers || []);
    } catch (error) {
      console.error('Failed to fetch papers:', error);
      setPapers([]);
    } finally {
      setLoading(false);
    }
  }, [selectedDate, session]);

  useEffect(() => {
    fetchPapers();
  }, [fetchPapers]);

  const loadTriage = useCallback(async () => {
    if (!user) return;
    try {
      const rows = await fetchTriage(selectedDate);
      setTriage(Object.fromEntries(rows.map((r) => [r.paper_url, r])));
    } catch (error) {
      console.error('Failed to load triage state:', error);
      setTriage({});
    }
  }, [selectedDate, user]);

  useEffect(() => {
    loadTriage();
  }, [loadTriage]);

  const loadQueue = useCallback(async () => {
    if (!user) return;
    setQueueLoading(true);
    try {
      const [q, l] = await Promise.all([fetchLaterQueue(), fetchLearned()]);
      setQueue(q);
      setLearned(l);
    } catch (error) {
      console.error('Failed to load queue:', error);
    } finally {
      setQueueLoading(false);
    }
  }, [user]);

  useEffect(() => {
    loadQueue();
  }, [loadQueue]);

  useEffect(() => {
    if (!user) return;
    fetchThemes()
      .then(setThemes)
      .catch((error) => console.error('Failed to load themes:', error));
  }, [user]);

  const handlePaperClick = async (paper: Paper) => {
    // Open paper in new tab
    window.open(paper.url, '_blank', 'noopener,noreferrer');

    // Mark as clicked via PATCH
    const token = session?.access_token;
    if (token) {
      try {
        await fetch(`${API_URL}/research-papers`, {
          method: 'PATCH',
          headers: {
            'Authorization': `Bearer ${token}`,
            'Content-Type': 'application/json',
          },
          body: JSON.stringify({
            date: selectedDate,
            paper_url: paper.url,
          }),
        });

        // Update local state
        setPapers(prev =>
          prev.map(p =>
            p.url === paper.url ? { ...p, clicked: true } : p
          )
        );
      } catch (error) {
        console.error('Failed to track click:', error);
      }
    }
  };

  const handleTriage = async (paper: Paper, status: TriageStatus) => {
    if (!user) return;

    // Soft cap: one unfinished Learn pick per day. Offer to demote the previous one.
    const previous =
      status === 'learn'
        ? Object.values(triage).find(
            (r) => r.status === 'learn' && !r.learned_at && r.paper_url !== paper.url
          )
        : undefined;

    try {
      const row = await upsertTriage(user.id, paper, selectedDate, status);
      setTriage((prev) => ({ ...prev, [paper.url]: row }));
      loadQueue();

      if (previous) {
        toast({
          title: 'One Learn pick per day is the goal',
          description: `"${previous.title}" is also marked Learn. Move it to Later?`,
          action: (
            <ToastAction
              altText="Move previous pick to Later"
              onClick={async () => {
                try {
                  await setStatusById(previous.id, 'later');
                  setTriage((prev) => ({
                    ...prev,
                    [previous.paper_url]: { ...previous, status: 'later' },
                  }));
                  loadQueue();
                } catch (error) {
                  console.error('Failed to move pick to Later:', error);
                }
              }}
            >
              Move to Later
            </ToastAction>
          ),
        });
      }

      if (status === 'learn') setLearnRow(row);
    } catch (error) {
      console.error('Failed to save triage:', error);
      toast({
        title: 'Could not save triage',
        description: 'Check that the paper_triage table exists and you are signed in.',
        variant: 'destructive',
      });
    }
  };

  const handleQueueSkip = async (row: TriageRow) => {
    try {
      await setStatusById(row.id, 'skip');
      setTriage((prev) =>
        prev[row.paper_url] ? { ...prev, [row.paper_url]: { ...prev[row.paper_url], status: 'skip' } } : prev
      );
      loadQueue();
    } catch (error) {
      console.error('Failed to skip:', error);
    }
  };

  // Papers from other days are not in the selected day's list, so fetch the
  // paper's own day when it differs.
  const fetchDayPapers = async (date: string): Promise<Paper[]> => {
    const token = session?.access_token;
    if (!token) return [];
    const response = await fetch(`${API_URL}/research-papers?date=${date}`, {
      headers: {
        Authorization: `Bearer ${token}`,
        'Content-Type': 'application/json',
      },
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data: DayData = await response.json();
    return data.papers || [];
  };

  const handleQueueStart = async (row: TriageRow) => {
    // Re-read the row so the sheet never starts from a stale snapshot.
    let target = row;
    try {
      const [fresh] = await fetchTriageByIds([row.id]);
      if (fresh) target = fresh;
    } catch (error) {
      console.error('Failed to refresh triage row:', error);
    }

    // Promote to Learn only while the paper is not yet learned. Opening the
    // notes of a learned paper must not change its decision.
    if (target.status !== 'learn' && !target.learned_at) {
      try {
        await setStatusById(target.id, 'learn');
        target = { ...target, status: 'learn' };
        loadQueue();
      } catch (error) {
        console.error('Failed to mark Learn:', error);
        return;
      }
    }

    let otherDayPaper: Paper | undefined;
    if (target.paper_date !== selectedDate) {
      try {
        const dayPapers = await fetchDayPapers(target.paper_date);
        otherDayPaper = dayPapers.find((p) => p.url === target.paper_url);
      } catch (error) {
        console.error('Failed to load the paper day:', error);
      }
    }
    setLearnPaper(otherDayPaper);
    setLearnRow(target);
  };

  const navigateDate = (direction: number) => {
    const date = new Date(selectedDate);
    date.setDate(date.getDate() + direction);
    setSelectedDate(date.toISOString().split('T')[0]);
  };

  const summaryPapers = papers.filter(p => p.tier === 'summary');
  const deepDivePapers = papers.filter(p => p.tier === 'deep_dive');
  const hasTaggedSummary = summaryPapers.some(p => paperTags(p).length > 0);
  const filteredSummary = tagFilter
    ? summaryPapers.filter(p => paperTags(p).includes(tagFilter))
    : summaryPapers;

  // Progress counts the featured papers; fall back to all papers when a day has none.
  const progressSet = deepDivePapers.length > 0 ? deepDivePapers : papers;
  const triagedCount = progressSet.filter(p => triage[p.url]).length;
  const triagedAll = papers.filter(p => triage[p.url]).length;

  if (!session) {
    return (
      <div className="px-4 py-8 max-w-2xl mx-auto">
        <div className="flex items-center gap-3 mb-6">
          <FlaskConical className="h-8 w-8 text-blue-600" />
          <h1 className="text-2xl font-bold text-gray-900">Research Triage</h1>
        </div>
        <Card>
          <CardContent className="py-12 text-center text-gray-500">
            Please sign in to view research papers.
          </CardContent>
        </Card>
      </div>
    );
  }

  return (
    <div className="px-4 py-8">
      <div className="flex items-center justify-between mb-4 flex-wrap gap-3">
        <div className="flex items-center gap-3">
          <FlaskConical className="h-8 w-8 text-blue-600" />
          <h1 className="text-2xl font-bold text-gray-900">Research Triage</h1>
        </div>

        {/* Date navigation */}
        <div className="flex items-center gap-2">
          <Button variant="outline" size="icon" onClick={() => navigateDate(-1)}>
            <ChevronLeft className="h-4 w-4" />
          </Button>
          <Input
            type="date"
            value={selectedDate}
            onChange={(e) => setSelectedDate(e.target.value)}
            className="w-40"
          />
          <Button variant="outline" size="icon" onClick={() => navigateDate(1)}>
            <ChevronRight className="h-4 w-4" />
          </Button>
        </div>
      </div>

      {/* Stepper */}
      <div className="flex items-center gap-2 mb-6 text-sm text-gray-600 flex-wrap">
        <Badge variant="secondary">1 Triage ~3m</Badge>
        <span>&rarr;</span>
        <Badge variant="secondary">2 Learn ~15m</Badge>
        <span>&rarr;</span>
        <Badge variant="secondary">3 Theme ~2m</Badge>
        {papers.length > 0 && (
          <span className="ml-2 font-medium text-gray-800">
            {triagedCount}/{progressSet.length} triaged
            {progressSet !== papers && triagedAll > triagedCount ? ` (${triagedAll}/${papers.length} overall)` : ''}
          </span>
        )}
      </div>

      <Tabs defaultValue="today">
        <TabsList className="mb-4">
          <TabsTrigger value="today">Today</TabsTrigger>
          <TabsTrigger value="queue">Learn &amp; Later</TabsTrigger>
          <TabsTrigger value="themes">Themes</TabsTrigger>
        </TabsList>

        <TabsContent value="today">
          {loading ? (
            <div className="flex justify-center py-12">
              <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-blue-600" />
            </div>
          ) : papers.length === 0 ? (
            <Card>
              <CardContent className="py-12 text-center text-gray-500">
                No research papers processed for {selectedDate}.
              </CardContent>
            </Card>
          ) : (
            <div className="space-y-8">
              {/* Deep-dive papers section */}
              {deepDivePapers.length > 0 && (
                <section>
                  <h2 className="text-lg font-semibold text-gray-800 mb-3">
                    Featured Papers ({deepDivePapers.length})
                  </h2>
                  <div className="grid gap-4 md:grid-cols-2">
                    {deepDivePapers.map((paper) => (
                      <DeepDiveCard
                        key={paper.url}
                        paper={paper}
                        status={triage[paper.url]?.status as TriageStatus | undefined}
                        onTriage={(s) => handleTriage(paper, s)}
                        onOpen={() => handlePaperClick(paper)}
                      />
                    ))}
                  </div>
                </section>
              )}

              {/* Summary papers section */}
              {summaryPapers.length > 0 && (
                <section>
                  <h2 className="text-lg font-semibold text-gray-800 mb-3">
                    Other Papers ({filteredSummary.length}
                    {tagFilter ? ` of ${summaryPapers.length}` : ''})
                  </h2>
                  {hasTaggedSummary && (
                    <div className="flex flex-wrap gap-1.5 mb-3">
                      <Badge
                        variant={tagFilter === null ? 'default' : 'outline'}
                        className="cursor-pointer"
                        onClick={() => setTagFilter(null)}
                      >
                        All
                      </Badge>
                      {ALL_FOCUS_TAGS.map((t) => (
                        <Badge
                          key={t}
                          variant="outline"
                          className={`cursor-pointer ${tagFilter === t ? `${tagClass(t)} ring-2 ring-offset-1 ring-gray-400` : ''}`}
                          onClick={() => setTagFilter(tagFilter === t ? null : t)}
                        >
                          {tagLabel(t)}
                        </Badge>
                      ))}
                    </div>
                  )}
                  <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-3">
                    {filteredSummary.map((paper) => (
                      <OtherPaperRow
                        key={paper.url}
                        paper={paper}
                        status={triage[paper.url]?.status as TriageStatus | undefined}
                        onTriage={(s) => handleTriage(paper, s)}
                        onOpen={() => handlePaperClick(paper)}
                      />
                    ))}
                  </div>
                </section>
              )}
            </div>
          )}
        </TabsContent>

        <TabsContent value="queue">
          <LaterQueue
            queue={queue}
            learned={learned}
            loading={queueLoading}
            onStart={handleQueueStart}
            onSkip={handleQueueSkip}
          />
        </TabsContent>

        {/* forceMount keeps unsaved theme-summary drafts alive when switching tabs. */}
        <TabsContent value="themes" forceMount className="data-[state=inactive]:hidden">
          <ThemesPanel
            themes={themes}
            refreshKey={themeRefresh}
            onThemeUpdated={(t) => setThemes((prev) => prev.map((x) => (x.id === t.id ? t : x)))}
          />
        </TabsContent>
      </Tabs>

      {user && (
        <LearnSession
          row={learnRow}
          paper={
            learnRow
              ? learnRow.paper_date === selectedDate
                ? papers.find((p) => p.url === learnRow.paper_url)
                : learnPaper
              : undefined
          }
          userId={user.id}
          themes={themes}
          onThemeCreated={(t) => setThemes((prev) => [...prev, t].sort((a, b) => a.name.localeCompare(b.name)))}
          onSaved={() => {
            setLearnRow(null);
            setThemeRefresh((n) => n + 1);
            loadQueue();
            loadTriage();
          }}
          onNotesPersisted={() => {
            // Notes are stored even though a theme link failed. Refresh the lists
            // so nothing shows stale data, and leave the sheet open for a retry.
            loadQueue();
            loadTriage();
          }}
          onClose={() => {
            setLearnRow(null);
            setLearnPaper(undefined);
          }}
        />
      )}
    </div>
  );
};

export default ResearchReview;
