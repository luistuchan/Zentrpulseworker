"""Public-facing caption cleanup; source/rights proof stays in review artifacts."""
import re

# Remove specific workflow notes, not mentions of music or AI in actual news.
_INTERNAL_SENTENCE = re.compile(
    r'(?im)(?:^|(?<=[.!?])\s+)(?:'
    r'No (?:AI voice|AI narration|music|stock footage)(?:\s*[,;]\s*no (?:AI voice|AI narration|music|stock footage)|\s+or\s+(?:AI voice|AI narration|music|stock footage))*'
    r'|This is the original speech, not a recreation'
    r'|Original speech only'
    r'|Verify creator permission and any third-party music before publishing'
    r'|Draft for your review'
    r')(?:[.!?](?=\s|$)|(?=[ \t]*$))',re.I|re.M)


def public_text(text):
    value=_INTERNAL_SENTENCE.sub('',str(text or ''))
    return re.sub(r'\n{3,}','\n\n',value).strip()


def topic_hashtags(title,description='',category=''):
    # Deliberately avoid taking arbitrary words from a headline as hashtags.
    keywords=(public_text(title)+' '+public_text(description)).lower()
    patterns=[
        (r'\btrump\b','Trump'),
        (r'\bisrael\b','Israel'),
        (r'\b(?:u[.]s[.]|us|united states)\s+(?:military\s+)?aid\b','USAid'),
        (r'\bfarm bill\b','FarmBill'),
        (r'\b(?:white house|president|trump|congress|politics)\b','USPolitics'),
        (r'\bnasa\b','NASA'),
        (r'\b(?:iss|international space station)\b','ISS'),
        (r'\bspacewalk\b','Spacewalk'),
        (r'\b(?:astronaut|spacewalk|space station|nasa)\b','SpaceNews'),
        (r'\b(?:brain|neurology|cognitive)\b','BrainHealth'),
        (r'\b(?:dna|genetic|genetics|mitochondrial|inheritance)\b','Genetics'),
        (r'\b(?:science|research|researchers|scientists|protein|lipid|dna)\b','Science'),
        (r'\b(?:meta|facebook|instagram|whatsapp|technology|outage|software|artificial intelligence)\b','TechNews'),
        (r'\b(?:nba|basketball)\b','Basketball'),
        (r'\b(?:nfl|football)\b','Football'),
        (r'\b(?:soccer|premier league)\b','Football'),
        (r'\b(?:sports|football|basketball|soccer|athlete)\b','Sports'),
        (r'\b(?:film|movie|cinema|director|actor)\b','Film'),
        (r'\b(?:writer|writing|novel|author|literature|poems)\b','Writing'),
        (r'\b(?:music|musician|song|singer|concert)\b','Music'),
        (r'\b(?:podcast|interview|comedian|comedy)\b','Interview'),
    ]
    tags=[]
    for pattern,tag in patterns:
        if re.search(pattern,keywords) and tag not in tags:
            tags.append(tag)
    family={'world_news':'WorldNews','president':'USPolitics','sports':'Sports','science':'Science',
            'movies':'Film','creators':'Creators','culture':'Culture','music':'Music'}.get(category)
    if family and family not in tags:tags.append(family)
    return ' '.join('#'+tag for tag in tags[:5]+['ZENTRPulse'])
