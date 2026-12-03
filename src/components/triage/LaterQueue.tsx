import { Card, CardContent } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { BookOpen, ExternalLink, X } from 'lucide-react';
import TagBadges from './TagBadges';
import type { TriageRow } from './triageApi';

interface Props {
  queue: TriageRow[];
  learned: TriageRow[];
  loading: boolean;
  onStart: (row: TriageRow) => void;
  onSkip: (row: TriageRow) => void;
}

const Row = ({ row, children }: { row: TriageRow; children: React.ReactNode }) => (
  <div className="rounded-md border bg-white p-3 space-y-1.5">
    <div className="flex items-start justify-between gap-2">
      <a
        href={row.paper_url}
        target="_blank"
        rel="noopener noreferrer"
        className="text-sm font-medium leading-tight hover:underline"
      >
        {row.title}
        <ExternalLink className="inline h-3 w-3 ml-1 text-gray-400" />
      </a>
      <span className="text-xs text-gray-400 shrink-0">{row.paper_date}</span>
    </div>
    <TagBadges tags={row.focus_tags} />
    <div className="flex items-center justify-between gap-2">{children}</div>
  </div>
);

const LaterQueue = ({ queue, learned, loading, onStart, onSkip }: Props) => {
  if (loading) {
    return (
      <div className="flex justify-center py-12">
        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-blue-600" />
      </div>
    );
  }

  return (
    <div className="space-y-8">
      <section>
        <h2 className="text-lg font-semibold text-gray-800 mb-3">Learn and Later queue ({queue.length})</h2>
        {queue.length === 0 ? (
          <Card>
            <CardContent className="py-8 text-center text-gray-500">
              Nothing queued. Mark papers Learn or Later on the Today tab.
            </CardContent>
          </Card>
        ) : (
          <div className="grid gap-3 md:grid-cols-2">
            {queue.map((row) => (
              <Row key={row.id} row={row}>
                <Badge variant={row.status === 'learn' ? 'default' : 'outline'} className="text-xs">
                  {row.status === 'learn' ? 'Learn' : 'Later'}
                </Badge>
                <div className="flex gap-1.5">
                  <Button size="sm" onClick={() => onStart(row)}>
                    <BookOpen className="h-3.5 w-3.5 mr-1" />
                    Learn now
                  </Button>
                  <Button size="sm" variant="outline" onClick={() => onSkip(row)}>
                    <X className="h-3.5 w-3.5 mr-1" />
                    Skip
                  </Button>
                </div>
              </Row>
            ))}
          </div>
        )}
      </section>

      <section>
        <h2 className="text-lg font-semibold text-gray-800 mb-3">Learned ({learned.length})</h2>
        {learned.length === 0 ? (
          <p className="text-sm text-gray-500">No completed sessions yet.</p>
        ) : (
          <div className="grid gap-3 md:grid-cols-2">
            {learned.map((row) => (
              <Row key={row.id} row={row}>
                <span className="text-xs text-gray-500">
                  Learned {row.learned_at ? new Date(row.learned_at).toLocaleDateString() : ''}
                </span>
                <Button size="sm" variant="outline" onClick={() => onStart(row)}>
                  Review notes
                </Button>
              </Row>
            ))}
          </div>
        )}
      </section>
    </div>
  );
};

export default LaterQueue;
