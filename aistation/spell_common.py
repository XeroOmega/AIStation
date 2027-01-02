"""The most common English words, most common first (about 600; a tie-break for spell.suggest: when two words are
equally close, the more common one comes first: "realy" -> "really" before "relay"). Written from general
knowledge of English word frequency, no data file needed."""

EN = """
the be to of and a in that have i it for not on with he as you do at this but his by from they we say her she or
an will my one all would there their what so up out if about who get which go me when make can like time no just
him know take people into year your good some could them see other than then now look only come its over think
also back after use two how our work first well way even new want because any these give day most us is are was
were been has had did said does done going made got went came saw took thought told found gave asked seemed felt
really very much more many such own same right still here why where while should each those too few may might
must shall through between under again before never always often something nothing anything everything someone
anyone everyone thing things man men woman women child children life world hand part place case week company
system program question government number night point home water room mother area money story fact month lot
study book eye job word business issue side kind head house service friend father power hour game line end
member law car city community name president team minute idea kid body information school face others level
office door health person art war history party result change morning reason research girl guy moment air
teacher force education foot boy age policy process music market sense nation plan college interest death
experience effect class control care field development role effort rate heart drug show leader light voice wife
police mind price report decision son view relationship town road arm difference value building action model
season society tax director position player record paper space ground form event official matter center couple
site project activity star table need court oil situation cost industry figure street image phone data picture
practice piece land product doctor wall patient worker news test movie north love support technology step baby
computer type attention film tree source organization hair window evidence population truth song deal street
problem file code error list test build run start stop open close read write send help check need keep let put
set show try call move live believe hold bring happen begin seem turn leave mean feel become provide sit stand
lose pay meet include continue learn lead understand watch follow create speak allow add spend grow offer
remember love consider appear buy wait serve die expect build stay fall cut reach kill remain suggest raise pass
sell require decide return explain hope develop carry break receive agree support hit produce eat cover catch
draw choose cause point happen wish fix update install save load change
great little old big high different small large next early young important public bad able last long best sure
free better low late hard real whole major clear full special easy strong certain likely black white red open
short simple single true wrong fine ready happy possible available local main common whole recent similar
several various final general personal natural current private past human dark particular political social
probably actually already almost enough quite however perhaps maybe together usually later finally rather
soon yet ever around without within against during among toward across behind along since until upon though
although whether unless instead else once twice today tomorrow yesterday tonight away down off above below
please thanks thank sorry yes okay ok hello
""".split()

RANK = {}
for _i, _w in enumerate(EN):
    RANK.setdefault(_w, _i)


def rank(word, lang):
    """0 = the most common; a large number for words not in the list (or other languages)."""
    if not (lang or "").startswith("en"):
        return 10 ** 6
    return RANK.get(word, 10 ** 6)
