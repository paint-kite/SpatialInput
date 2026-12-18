"""Small offline suggestions for a prefix supplied by the keyboard model."""

# Seed words from the supplied Neon keyboard prototype, with common chat phrases.
_EN = """
hello help helpful helmet here hero home how hand hands happy have hear headset
world worlds worldwide work working would wonderful window windows welcome water
where when what who why will want with without wait waiting way well we which
space spatial input keyboard key keys virtual overlay design system cursor swipe
focus mode mouse motion move microphone mute muted menu more message meet meeting
thanks thank that this there their think thing time the these those they then
today tomorrow together team test testing text type typing turn touch track
tracking quick quiet quest ready render right left light layout later launch
great good goodbye game games going go got get give group join just jump
vrchat voice video view stay immersed please play player panel point press
preview alpha about after again all also are avatar back before better border
button clean clear close color code come controller click chat change check
can could did done desktop down does edit enter english from friend friends
fine for first find full hang hi hide high hold invite into know like load
look love lobby listen last little let live link local next nice night now
no not need name new nothing okay open online off one other out only over
pause position problem private practice room return really see send select
settings show sound sorry speak start stop sure switch screen scroll short
small same soon some something still save share scene support talk try two
under use user up very version yes you your zoom
""".split()

def _valid(prefix):
    return (isinstance(prefix, str) and 1 <= len(prefix) <= 16
            and prefix.isascii() and prefix.isalpha())


def english_words(prefix):
    if not _valid(prefix):
        return ()
    prefix = prefix.lower()
    return tuple(w for w in _EN if len(w) > len(prefix) and w.startswith(prefix))[:16]
