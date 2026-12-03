import { Badge } from '@/components/ui/badge';
import { tagClass, tagLabel } from './focusTags';

const TagBadges = ({ tags }: { tags?: string[] }) => {
  if (!tags || tags.length === 0) return null;
  return (
    <div className="flex flex-wrap gap-1">
      {tags.map((t) => (
        <Badge key={t} variant="outline" className={`text-xs ${tagClass(t)}`}>
          {tagLabel(t)}
        </Badge>
      ))}
    </div>
  );
};

export default TagBadges;
