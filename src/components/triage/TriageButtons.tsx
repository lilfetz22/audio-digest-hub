import { Button } from '@/components/ui/button';
import { BookOpen, Clock, X } from 'lucide-react';
import type { TriageStatus } from './triageApi';

interface Props {
  current?: TriageStatus;
  onPick: (status: TriageStatus) => void;
}

const TriageButtons = ({ current, onPick }: Props) => (
  <div className="flex gap-1.5">
    <Button
      size="sm"
      variant={current === 'learn' ? 'default' : 'outline'}
      onClick={() => onPick('learn')}
    >
      <BookOpen className="h-3.5 w-3.5 mr-1" />
      Learn
    </Button>
    <Button
      size="sm"
      variant={current === 'later' ? 'default' : 'outline'}
      onClick={() => onPick('later')}
    >
      <Clock className="h-3.5 w-3.5 mr-1" />
      Later
    </Button>
    <Button
      size="sm"
      variant={current === 'skip' ? 'secondary' : 'outline'}
      onClick={() => onPick('skip')}
    >
      <X className="h-3.5 w-3.5 mr-1" />
      Skip
    </Button>
  </div>
);

export default TriageButtons;
