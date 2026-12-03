import { useState } from 'react';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { Check, ChevronDown, ExternalLink } from 'lucide-react';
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

const Section = ({ label, text }: { label: string; text?: string }) =>
  text ? (
    <div>
      <div className="text-xs font-semibold text-gray-700">{label}</div>
      <p className="text-xs text-gray-600">{text}</p>
    </div>
  ) : null;

const DeepDiveCard = ({ paper, status, onTriage, onOpen }: Props) => {
  const [open, setOpen] = useState(false);
  const card = paper.card;
  const hook = paperHook(paper);
  const snippet = paper.abstract.length > 200 ? paper.abstract.substring(0, 200) + '...' : paper.abstract;

  return (
    <Card className={`transition-all ${status ? 'opacity-60 border-green-300' : 'hover:shadow-md'}`}>
      <CardHeader className="pb-2">
        <div className="flex items-start justify-between gap-2">
          <CardTitle className="text-sm font-medium leading-tight">{paper.title}</CardTitle>
          <div className="flex items-center gap-1.5 shrink-0">
            {(status || paper.clicked) && <Check className="h-4 w-4 text-green-600" />}
            <Badge variant="default" className="text-xs">{paper.score}</Badge>
            <button
              type="button"
              onClick={onOpen}
              aria-label="Open paper"
              className="text-gray-400 hover:text-gray-700"
            >
              <ExternalLink className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      </CardHeader>
      <CardContent className="pt-0 space-y-3">
        {hook ? (
          <p className="text-sm text-gray-800">{hook}</p>
        ) : (
          <p className="text-xs text-gray-600">{snippet}</p>
        )}
        <TagBadges tags={paperTags(paper)} />
        {card?.hype_check && (
          <p className="text-xs italic text-gray-600">Hype check: {card.hype_check}</p>
        )}
        {card && (
          <Collapsible open={open} onOpenChange={setOpen}>
            <CollapsibleTrigger asChild>
              <Button variant="ghost" size="sm" className="px-1 h-7 text-xs">
                <ChevronDown className={`h-3.5 w-3.5 mr-1 transition-transform ${open ? 'rotate-180' : ''}`} />
                {open ? 'Hide details' : 'Show details'}
              </Button>
            </CollapsibleTrigger>
            <CollapsibleContent className="space-y-2 pt-2">
              <Section label="Problem" text={card.problem} />
              <Section label="Mechanism" text={card.mechanism} />
              <Section label="Latency / cost" text={card.tradeoffs?.latency_cost} />
              <Section label="Failure modes" text={card.tradeoffs?.failure_modes} />
              <Section label="Data requirements" text={card.tradeoffs?.data_requirements} />
              <Section label="So what" text={card.so_what} />
            </CollapsibleContent>
          </Collapsible>
        )}
        <div className="flex items-center justify-between gap-2 flex-wrap">
          <Badge variant="outline" className="text-xs">
            {paper.source === 'arxiv' ? 'Arxiv' : 'HuggingFace'}
          </Badge>
          <TriageButtons current={status} onPick={onTriage} />
        </div>
      </CardContent>
    </Card>
  );
};

export default DeepDiveCard;
