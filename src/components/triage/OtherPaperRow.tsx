import { Badge } from '@/components/ui/badge';
import { Check, ExternalLink } from 'lucide-react';
import TagBadges from './TagBadges';
import TriageButtons from './TriageButtons';
import { paperHook, paperTags } from './triageApi';
import type { Paper, TriageStatus } from './triageApi';

interface Props {
  paper: Paper;
  status?: TriageStatus;
  onTriage: (status: TriageStatus) => void;
  onOpen: () => void;
}

const OtherPaperRow = ({ paper, status, onTriage, onOpen }: Props) => {
  const hook = paperHook(paper);
  const snippet = paper.abstract.length > 200 ? paper.abstract.substring(0, 200) + '...' : paper.abstract;

  return (
    <div
      className={`rounded-md border bg-white p-3 space-y-1.5 ${
        status ? 'opacity-60 border-green-300' : ''
      }`}
    >
      <div className="flex items-start justify-between gap-2">
        <button
          type="button"
          onClick={onOpen}
          className="text-left text-sm font-medium leading-tight hover:underline"
        >
          {paper.title}
        </button>
        <div className="flex items-center gap-1.5 shrink-0">
          {(status || paper.clicked) && <Check className="h-4 w-4 text-green-600" />}
          <Badge variant="secondary" className="text-xs">{paper.score}</Badge>
          <ExternalLink className="h-3.5 w-3.5 text-gray-400" />
        </div>
      </div>
      {hook && <p className="text-sm text-gray-800">{hook}</p>}
      <TagBadges tags={paperTags(paper)} />
      <p className="text-xs text-gray-600">{snippet}</p>
      <div className="flex items-center justify-between gap-2 flex-wrap">
        <Badge variant="outline" className="text-xs">
          {paper.source === 'arxiv' ? 'Arxiv' : 'HuggingFace'}
        </Badge>
        <TriageButtons current={status} onPick={onTriage} />
      </div>
    </div>
  );
};

export default OtherPaperRow;
