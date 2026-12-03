import { useEffect, useState } from 'react';
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { Label } from '@/components/ui/label';
import { Badge } from '@/components/ui/badge';
import { ExternalLink, Eye, Plus, Timer } from 'lucide-react';
import { useToast } from '@/hooks/use-toast';
import TagBadges from './TagBadges';
import {
  createTheme,
  fetchThemeLinks,
  linkTheme,
  saveNotes,
  unlinkTheme,
} from './triageApi';
import type { NoteFields, Paper, ThemeRow, TriageRow } from './triageApi';

const SESSION_SECONDS = 15 * 60;

const NOTE_FIELDS: { key: keyof NoteFields; label: string; hint: string }[] = [
  { key: 'note_problem', label: 'Problem', hint: 'What problem is this paper solving?' },
  { key: 'note_mechanism', label: 'Mechanism', hint: 'How does it actually work?' },
  { key: 'note_so_what', label: 'So what', hint: 'How does it change how we build, evaluate or govern systems?' },
  { key: 'teach_exec', label: '30-sec exec version', hint: 'Teach it to an executive in 30 seconds.' },
  { key: 'teach_technical', label: '2-min technical version', hint: 'Trade-offs: latency/cost, failure modes, data requirements.' },
];

interface Props {
  row: TriageRow | null;
  paper?: Paper;
  userId: string;
  themes: ThemeRow[];
  onThemeCreated: (theme: ThemeRow) => void;
  onSaved: () => void;
  onClose: () => void;
}

interface BodyProps extends Omit<Props, 'row' | 'onClose'> {
  row: TriageRow;
}

const LearnBody = ({ row, paper, userId, themes, onThemeCreated, onSaved }: BodyProps) => {
  const { toast } = useToast();
  const [notes, setNotes] = useState<NoteFields>({
    note_problem: row.note_problem ?? '',
    note_mechanism: row.note_mechanism ?? '',
    note_so_what: row.note_so_what ?? '',
    teach_exec: row.teach_exec ?? '',
    teach_technical: row.teach_technical ?? '',
  });
  const [revealed, setRevealed] = useState(false);
  const [timerOn, setTimerOn] = useState(false);
  const [remaining, setRemaining] = useState(SESSION_SECONDS);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [initialLinks, setInitialLinks] = useState<Set<string>>(new Set());
  const [newTheme, setNewTheme] = useState('');
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let cancelled = false;
    fetchThemeLinks()
      .then((links) => {
        if (cancelled) return;
        const ids = new Set(links.filter((l) => l.triage_id === row.id).map((l) => l.theme_id));
        setSelected(ids);
        setInitialLinks(ids);
      })
      .catch((e) => console.error('Failed to load theme links:', e));
    return () => {
      cancelled = true;
    };
  }, [row.id]);

  useEffect(() => {
    if (!timerOn) return;
    const id = setInterval(() => {
      setRemaining((r) => (r <= 1 ? 0 : r - 1));
    }, 1000);
    return () => clearInterval(id);
  }, [timerOn]);

  const wroteSomething = Object.values(notes).some((v) => v.trim().length > 0);
  const mm = String(Math.floor(remaining / 60)).padStart(2, '0');
  const ss = String(remaining % 60).padStart(2, '0');

  const toggleTheme = (id: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const handleCreateTheme = async () => {
    const name = newTheme.trim();
    if (!name) return;
    const existing = themes.find((t) => t.name.toLowerCase() === name.toLowerCase());
    if (existing) {
      setSelected((prev) => new Set(prev).add(existing.id));
      setNewTheme('');
      return;
    }
    try {
      const theme = await createTheme(userId, name);
      onThemeCreated(theme);
      setSelected((prev) => new Set(prev).add(theme.id));
      setNewTheme('');
    } catch (e) {
      console.error('Failed to create theme:', e);
      toast({ title: 'Could not create theme', variant: 'destructive' });
    }
  };

  const handleSave = async () => {
    setSaving(true);
    try {
      await saveNotes(row.id, { ...notes, learned_at: new Date().toISOString() });
      for (const id of selected) {
        if (!initialLinks.has(id)) await linkTheme(row.id, id);
      }
      for (const id of initialLinks) {
        if (!selected.has(id)) await unlinkTheme(row.id, id);
      }
      toast({ title: 'Saved', description: 'Marked as learned.' });
      onSaved();
    } catch (e) {
      console.error('Failed to save notes:', e);
      toast({ title: 'Save failed', description: 'Your notes were not saved.', variant: 'destructive' });
    } finally {
      setSaving(false);
    }
  };

  const card = paper?.card;

  return (
    <div className="space-y-5 pb-8">
      <div className="flex items-center justify-between gap-2">
        <a
          href={row.paper_url}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex items-center gap-1 text-sm text-blue-600 hover:underline"
        >
          <ExternalLink className="h-3.5 w-3.5" />
          Open paper
        </a>
        <div className="flex items-center gap-2">
          {timerOn && (
            <span className={`font-mono text-sm ${remaining === 0 ? 'text-red-600' : 'text-gray-700'}`}>
              {mm}:{ss}
            </span>
          )}
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              if (timerOn) {
                setTimerOn(false);
                setRemaining(SESSION_SECONDS);
              } else {
                setTimerOn(true);
              }
            }}
          >
            <Timer className="h-3.5 w-3.5 mr-1" />
            {timerOn ? 'Stop timer' : '15-min timer'}
          </Button>
        </div>
      </div>

      <TagBadges tags={row.focus_tags} />

      {NOTE_FIELDS.map((f) => (
        <div key={f.key} className="space-y-1">
          <Label htmlFor={`note-${f.key}`}>{f.label}</Label>
          <Textarea
            id={`note-${f.key}`}
            value={notes[f.key]}
            placeholder={f.hint}
            rows={f.key === 'teach_technical' ? 4 : 3}
            onChange={(e) => setNotes((prev) => ({ ...prev, [f.key]: e.target.value }))}
          />
        </div>
      ))}

      <div className="space-y-2">
        <Button
          variant="outline"
          size="sm"
          disabled={!wroteSomething}
          onClick={() => setRevealed((r) => !r)}
        >
          <Eye className="h-3.5 w-3.5 mr-1" />
          {revealed ? 'Hide AI breakdown' : 'Reveal AI breakdown'}
        </Button>
        {!wroteSomething && (
          <p className="text-xs text-gray-500">Write your own answer first to unlock the AI breakdown.</p>
        )}
        {revealed && (
          <div className="rounded-md border bg-gray-50 p-3 space-y-2 text-xs text-gray-700">
            {card ? (
              <>
                <p><span className="font-semibold">Problem:</span> {card.problem}</p>
                <p><span className="font-semibold">Mechanism:</span> {card.mechanism}</p>
                <p><span className="font-semibold">So what:</span> {card.so_what}</p>
                <p><span className="font-semibold">30-sec exec:</span> {card.exec_takeaway}</p>
                <p><span className="font-semibold">Latency / cost:</span> {card.tradeoffs?.latency_cost}</p>
                <p><span className="font-semibold">Failure modes:</span> {card.tradeoffs?.failure_modes}</p>
                <p><span className="font-semibold">Data requirements:</span> {card.tradeoffs?.data_requirements}</p>
                <p><span className="font-semibold">Hype check:</span> {card.hype_check}</p>
              </>
            ) : (
              <p>No AI breakdown is available for this paper (only top deep-dive papers get one, and only on days processed after cards were added).</p>
            )}
          </div>
        )}
      </div>

      <div className="space-y-2">
        <Label>Themes</Label>
        <div className="flex flex-wrap gap-1.5">
          {themes.length === 0 && <span className="text-xs text-gray-500">No themes yet. Create one below.</span>}
          {themes.map((t) => (
            <Badge
              key={t.id}
              variant={selected.has(t.id) ? 'default' : 'outline'}
              className="cursor-pointer"
              onClick={() => toggleTheme(t.id)}
            >
              {t.name}
            </Badge>
          ))}
        </div>
        <div className="flex gap-2">
          <Input
            value={newTheme}
            placeholder="New theme, e.g. agent reliability"
            onChange={(e) => setNewTheme(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                e.preventDefault();
                handleCreateTheme();
              }
            }}
          />
          <Button variant="outline" size="icon" onClick={handleCreateTheme} aria-label="Create theme">
            <Plus className="h-4 w-4" />
          </Button>
        </div>
      </div>

      <Button onClick={handleSave} disabled={saving} className="w-full">
        {saving ? 'Saving...' : 'Save and mark learned'}
      </Button>
    </div>
  );
};

const LearnSession = ({ row, onClose, ...rest }: Props) => (
  <Sheet open={row !== null} onOpenChange={(o) => { if (!o) onClose(); }}>
    <SheetContent className="w-full sm:max-w-xl overflow-y-auto">
      <SheetHeader className="mb-4">
        <SheetTitle className="leading-tight">{row?.title ?? 'Learn'}</SheetTitle>
        <SheetDescription>
          Write your own answers first, then reveal the AI breakdown to compare.
        </SheetDescription>
      </SheetHeader>
      {row && <LearnBody key={row.id} row={row} {...rest} />}
    </SheetContent>
  </Sheet>
);

export default LearnSession;
