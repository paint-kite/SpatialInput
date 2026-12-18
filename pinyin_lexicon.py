"""Mandarin syllables shared by next-letter prediction and glide input."""

# Common Mandarin syllables, ordered roughly by how often they are useful.
# The spelling "v" stands for "ü".
SYLLABLES = """
a ai an ang ao
ba bai ban bang bao bei ben beng bi bian biao bie bin bing bo bu
ca cai can cang cao ce cei cen ceng cha chai chan chang chao che chen cheng chi chong chou chu chua chuai chuan chuang chui chun chuo
ci cong cou cu cuan cui cun cuo
da dai dan dang dao de dei deng di dia dian diao die ding diu dong dou du duan dui dun duo
e ei en eng er
fa fan fang fei fen feng fo fou fu
ga gai gan gang gao ge gei gen geng gong gou gu gua guai guan guang gui gun guo
ha hai han hang hao he hei hen heng hong hou hu hua huai huan huang hui hun huo
ji jia jian jiang jiao jie jin jing jiong jiu ju juan jue jun
ka kai kan kang kao ke ken keng kong kou ku kua kuai kuan kuang kui kun kuo
la lai lan lang lao le lei leng li lia lian liang liao lie lin ling liu lo long lou lu luan lun luo lv lve
ma mai man mang mao me mei men meng mi mian miao mie min ming miu mo mou mu
na nai nan nang nao ne nei nen neng ng ni nian niang niao nie nin ning niu nong nou nu nuan nuo nv nve
o ou
pa pai pan pang pao pei pen peng pi pian piao pie pin ping po pou pu
qi qia qian qiang qiao qie qin qing qiong qiu qu quan que qun
ran rang rao re ren reng ri rong rou ru rua ruan rui run ruo
sa sai san sang sao se sen seng sha shai shan shang shao she shei shen sheng shi shou shu shua shuai shuan shuang shui shun shuo
si song sou su suan sui sun suo
ta tai tan tang tao te teng ti tian tiao tie ting tong tou tu tuan tui tun tuo
wa wai wan wang wei wen weng wo wu
xi xia xian xiang xiao xie xin xing xiong xiu xu xuan xue xun
ya yan yang yao ye yi yin ying yo yong you yu yuan yue yun
za zai zan zang zao ze zei zen zeng zha zhai zhan zhang zhao zhe zhei zhen zheng zhi zhong zhou zhu zhua zhuai zhuan zhuang zhui zhun zhuo
zi zong zou zu zuan zui zun zuo
""".split()

SYLLABLE_RANK = {word: i for i, word in enumerate(
    "wo ni hao shi de guo zhong zai ma le mei you ya hen ta jia ren neng xie hui yao he qu "
    "bu men shen me zen yang na jiu ke yi dian lai shang xia wan tian ming jian".split())}


# Small conversational priors. Unlisted pairs remain reachable.
COMMON_TRANSITIONS = {
    (left, right)
    for row in """
wo,ni,ta:men zai you ye xiang yao ke bu shi de hai hui gan zhi neng ting kan qu lai jue
men:zai you yi ke xiang qu hai yao
zai:na gan zuo wan ma zhe jian yi
na:li er ge bian
zhe:li ge me yang shi bian xie
gan:ma shen jue
shen:me
zen:me yang
me:yang le shi shuo ban dong ren
wei:shen
ke:yi bu neng ai
bu:shi zhi yao hui yong dui neng tai hao dao liao cuo xing
mei:you shi wen guan
you:mei dian kong ren shi xi ma yi
shi:bu shen jian hou ma jie
xiang:yao qu chi kan ni
yao:bu qu shi wan
yi:qi xia dian ge hui yang jing zhi qian hou
xia:ci wu lai xian
shang:ci wu lai xian
jin,ming,zuo:tian
jin:nian qu lai
tian:qi wan xia tian kong
wan,zao:shang an
chi:fan
ting,kan:zhe jian dao bu de
zhi:dao
duo:me shao da
de:shi hua ma jian dao qi liao
hen,tai:hao xi kai da xiao
hao:de ma le ba a xiang kan wan chi ting jiu you
xie:xie ni
xi:huan tong
zhong:guo wen yu
guo:ren jia lai qu
shui:jiao
chu:lai qu
ying:gai yong yu wen
sheng:ri yin huo qi
kuai:le dian su
huan:ying le
huan,jian,shou:ji
dian:nao hua ying
shou:bing
kai:shi xin le
jiang,shuo:hua
gan,jue:de
dao:le jia
hui:jia lai qu er
zhen:de hao
da:jia kai
dou:shi zai yao you
an:quan
le:ma ba a
dai,deng,kan,ting,jiao,bang,gen,gei:wo ni ta
deng:yi deng hui
lai,qu,wan:le ma ba a yi
fang:jian
jian:pan mian
peng:you
""".splitlines() if row
    for subjects, objects in (row.split(":"),)
    for left in subjects.split(",")
    for right in objects.split()
}


CHAT_PINYIN = """
nihaoma zaima woaini woye wohao woshi woxiang wozaizheli womenqu wanle haode
meishi meiyou meiwenti meiguanxi buhui budui buyao buxing bushi buyongxie
zhidao buzhidao zhende zheshishenme zenmele zenmeban shenmeshi keyima keyide
zaoshanghao wanshanghao xinkule dengdeng dengyixia mashang yihui xianzai
zaijian baibai xiexieni xinxi xihuan kaixin huanying yiqi yihou changge
yinyue youxi youdian dian nao diannao shouji shoubing jianpan shuru shurufa
shubiao pingmu shengyin maikefeng tingdao tingbudao kandao kanbudao yuyan
zhongwen yingwen pinyin shijie pengyoumen zhaopian fangjian chuansong jiawo
""".split()


COMMON_PINYIN = """
nihao zhongguo xiexie zaijian women nimen tamen pengyou laoshi xuexi
gongzuo shijian jintian mingtian zaoshang wanan zaoan duibuqi meiguanxi
keyi bukeyi zenme yangzi shenme zheli nali renmen haochi haohao
""".split()
