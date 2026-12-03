import { useEffect, useState } from 'react';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/textarea';
import { ExternalLink } from 'lucide-react';
import { useToast } from '@/hooks/use-toast';
import { fetchThemeLinks, fetchTriageByIds, updateThemeSummary } from './triageApi';
import type { ThemeRow, TriageRow } from './triageApi';

interface Props {
  themes: ThemeRow[];
  refreshKey: number;
  onThemeUpdated: (theme: ThemeRow) => void;
}

const THIRTY_DAYS_MS = 30 * 24 * 60 * 60 * 1000;

const ThemesPanel = ({ themes, refreshKey, onThemeUpdated }: Props) => {
  const { toast } = useToast();
  const [links, setLinks] = useState<{ triage_id: string; theme_id: string }[]>([]);
  const [rows, setRows] = useState<Record<string, TriageRow>>({});
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      setLoading(true);
      try {
        const l = await fetchThemeLinks();
        const r = await fetchTriageByIds(Array.from(new Set(l.map((x) => x.triage_id))));
        if (cancelled) return;
        setLinks(l);
        setRows(Object.fromEntries(r.map((x) => [x.id, x])));
      } catch (e) {
        console.error('Failed to load themes:', e);
      } finally {
        if (!cancelled) setLoading(false);
      }
    };
    load();
    return () => {
      cancelled = true;
    };
  }, [refreshKey]);

  const papersFor = (themeId: string): TriageRow[] =>
    links
      .filter((l) => l.theme_id === themeId)
      .map((l) => rows[l.triage_id])
      .filter((r): r is TriageRow => Boolean(r))
      .sort((a, b) => b.paper_date.localeCompare(a.paper_date));

  const recentCount = (papers: TriageRow[]) => {
    const cutoff = Date.now() - THIRTY_DAYS_MS;
    return papers.filter((p) => new Date(p.paper_date).getTime() >= cutoff).length;
  };

  const sorted = themes
    .map((t) => {
      const papers = papersFor(t.id);
      return { theme: t, papers, recent: recentCount(papers) };
    })
    .sort((a, b) => b.recent - a.recent || a.theme.name.localeCompare(b.theme.name));

  const saveSummary = async (theme: ThemeRow) => {
    const text = drafts[theme.id];
    if (text === undefined) return;
    try {
      await updateThemeSummary(theme.id, text);
      onThemeUpdated({ ...theme, summary: text });
      setDrafts((d) => {
        const next = { ...d };
        delete next[theme.id];
        return next;
      });
      toast({ title: 'Theme summary saved' });
    } catch (e) {
      console.error('Failed to save summary:', e);
      toast({ title: 'Save failed', variant: 'destructive' });
    }
  };

  if (loading) {
    return (
      <div className="flex justify-center py-12">
        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-blue-600" />
      </div>
    );
  }

  if (themes.length === 0) {
    return (
      <Card>
        <CardContent className="py-12 text-center text-gray-500">
          No themes yet. Create one when you finish a Learn session.
        </CardContent>
      </Card>
    );
  }

  return (
    <div className="grid gap-4 md:grid-cols-2">
      {sorted.map(({ theme, papers, recent }) => {
        const draft = drafts[theme.id];
        return (
          <Card key={theme.id}>
            <CardHeader className="pb-2">
              <div className="flex items-center justify-between gap-2">
                <CardTitle className="text-base">{theme.name}</CardTitle>
                <Badge variant="secondary" className="text-xs">
                  {recent} in 30d / {papers.length} total
                </Badge>
              </div>
            </CardHeader>
            <CardContent className="space-y-3">
              <Textarea
                rows={4}
                placeholder="Running summary of what you know about this theme"
                value={draft ?? theme.summary ?? ''}
                onChange={(e) => setDrafts((d) => ({ ...d, [theme.id]: e.target.value }))}
              />
              {draft !== undefined && (
                <Button size="sm" onClick={() => saveSummary(theme)}>
                  Save summary
                </Button>
              )}
              <ul className="space-y-1">
                {papers.map((p) => (
                  <li key={p.id} className="text-xs text-gray-700 flex items-start gap-1.5">
                    <a
                      href={p.paper_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="hover:underline flex-1"
                    >
                      {p.title}
                    </a>
                    <span className="text-gray-400 shrink-0">{p.paper_date}</span>
                    <ExternalLink className="h-3 w-3 text-gray-400 shrink-0 mt-0.5" />
                  </li>
                ))}
              </ul>
            </CardContent>
          </Card>
        );
      })}
    </div>
  );
};

export default ThemesPanel;
