# SPDX-License-Identifier: GPL-2.0-or-later
"""PLAY BETA and PLAY ORIGINAL (bbport_two_play), and 1.9.10's notice (bbport_news), in every language besides English.
Keyed by the English text like bbport_lang; merged into its tables on import. {beta}, {original} and {report} are the
buttons' names in that language."""
import bbport_lang

KEYS = [
    'New engine (beta)',
    'The port you know',
    '{beta} starts a new engine for the game. It is a beta: it is still being tested, and things can go wrong.',
    'On our weakest test PC it was about 12 % faster than {original} (measured against version 1.9.8.8). Other PCs '
    'can differ.',
    'The first start prepares the graphics once. That can take one to three minutes.',
    'Online messages, bloodstains, ghosts and chalice dungeons work.',
    'Co-op and invasions work, also together with players of {original}.',
    'Seamless co-op and frame generation do not work in it yet. They are in {original}.',
    'Both use the same saves. The launcher backs them up before every start.',
    'If anything goes wrong: play with {original}, and tell us with the {report} button.',
    'The new engine needs version 1.09 of the game. Please use {original}.',
    'Before the first start of the BETA',
    'The new engine stopped with an error (code {code}).\n\n{original} starts the port you know. Please tell us with '
    'the {report} button: it saves what happened.',
    'There are two buttons now. {original} is the port you know: nothing changes in it, and every other way to start '
    'the game (Steam, shortcuts) uses it. {beta} starts a new engine that is still being tested. Try it, and tell us '
    'with the {report} button how it runs on your PC.',
]
TEXTS = {
    'ru': ['Новый движок (бета)', 'Порт, который вы знаете',
           '«{beta}» запускает игру на новом движке. Это бета: он ещё проверяется, и что-то может пойти не так.',
           'На нашем самом слабом ПК он был примерно на 12 % быстрее «{original}» (сравнивали с версией 1.9.8.8). '
           'На других ПК может быть иначе.',
           'При первом запуске один раз подготавливается графика. Это может занять от одной до трёх минут.',
           'Онлайн-сообщения, пятна крови, призраки и подземелья Чаши работают.',
           'Кооператив и вторжения работают, также с игроками «{original}».',
           'Бесшовный кооператив и генерация кадров в нём пока не работают. Они есть в «{original}».',
           'Оба используют одни и те же сохранения. Лаунчер делает их копию перед каждым запуском.',
           'Если что-то пойдёт не так: играйте через «{original}» и сообщите нам кнопкой «{report}».',
           'Новому движку нужна версия игры 1.09. Пожалуйста, используйте «{original}».',
           'Перед первым запуском BETA',
           'Новый движок остановился с ошибкой (код {code}).\n\n«{original}» запускает порт, который вы знаете. '
           'Пожалуйста, сообщите нам кнопкой «{report}»: она сохраняет, что произошло.',
           'Теперь здесь две кнопки. «{original}» — порт, который вы знаете: в нём ничего не меняется, и все другие '
           'способы запуска (Steam, ярлыки) используют его. «{beta}» запускает новый движок, который ещё проверяется. '
           'Попробуйте его и сообщите нам кнопкой «{report}», как он работает на вашем ПК.'],
    'ar': ['محرك جديد (تجريبي)', 'المنفذ الذي تعرفه',
           'يشغّل «{beta}» اللعبة بمحرك جديد. هذه نسخة تجريبية: ما زالت قيد الاختبار، وقد تحدث مشكلات.',
           'على أضعف جهاز اختبار لدينا كان أسرع بنحو 12% من «{original}» (مقارنةً بالإصدار 1.9.8.8). قد يختلف ذلك '
           'على الأجهزة الأخرى.',
           'يُجهِّز التشغيل الأول الرسومات مرة واحدة. قد يستغرق ذلك من دقيقة إلى ثلاث دقائق.',
           'تعمل الرسائل عبر الإنترنت وبقع الدم والأشباح وزنزانات الكأس.',
           'يعمل اللعب التعاوني والغزوات، بما في ذلك مع لاعبي «{original}».',
           'لا يعمل فيها بعد: اللعب التعاوني السلس وتوليد الإطارات. تجدهما في «{original}».',
           'يستخدم كلاهما ملفات الحفظ نفسها. ينسخها المشغّل احتياطيًا قبل كل تشغيل.',
           'إذا حدث خطأ ما: العب عبر «{original}»، وأخبرنا بزر «{report}».',
           'يحتاج المحرك الجديد إلى الإصدار 1.09 من اللعبة. يرجى استخدام «{original}».',
           'قبل أول تشغيل لنسخة BETA',
           'توقف المحرك الجديد بخطأ (الرمز {code}).\n\nيشغّل «{original}» المنفذ الذي تعرفه. نرجو إخبارنا بزر '
           '«{report}»: فهو يحفظ ما حدث.',
           'يوجد الآن زران. «{original}» هو المنفذ الذي تعرفه: لا يتغير فيه شيء، وكل طرق التشغيل الأخرى (Steam '
           'والاختصارات) تستخدمه. «{beta}» يشغّل محركًا جديدًا ما زال قيد الاختبار. جرّبه وأخبرنا بزر «{report}» كيف '
           'يعمل على جهازك.'],
    'es': ['Motor nuevo (beta)', 'El port que conoces',
           '«{beta}» inicia el juego con un motor nuevo. Es una beta: todavía está en pruebas y algo puede fallar.',
           'En nuestro PC de pruebas más modesto fue cerca de un 12 % más rápido que «{original}» (frente a la '
           'versión 1.9.8.8). En otros PC puede variar.',
           'El primer inicio prepara los gráficos una sola vez. Puede tardar de uno a tres minutos.',
           'Los mensajes en línea, las manchas de sangre, los fantasmas y las mazmorras del cáliz funcionan.',
           'Hay cooperativo e invasiones, también con jugadores de «{original}».',
           'El cooperativo continuo y la generación de fotogramas todavía no funcionan en ella. Están en '
           '«{original}».',
           'Ambos usan las mismas partidas. El lanzador hace una copia antes de cada inicio.',
           'Si algo falla: juega con «{original}» y cuéntanoslo con el botón «{report}».',
           'El motor nuevo necesita la versión 1.09 del juego. Usa «{original}».',
           'Antes del primer inicio de la BETA',
           'El motor nuevo se detuvo con un error (código {code}).\n\n«{original}» inicia el port que conoces. '
           'Cuéntanoslo con el botón «{report}»: guarda lo que ha pasado.',
           'Ahora hay dos botones. «{original}» es el port que conoces: no cambia nada en él, y las demás formas de '
           'iniciar el juego (Steam, accesos directos) lo usan. «{beta}» inicia un motor nuevo que todavía está en '
           'pruebas. Pruébalo y cuéntanos con el botón «{report}» cómo funciona en tu PC.'],
    'pt': ['Motor novo (beta)', 'O port que você conhece',
           '"{beta}" inicia o jogo com um motor novo. É uma beta: ainda está em testes e algo pode dar errado.',
           'No nosso PC de testes mais fraco, foi cerca de 12% mais rápido que "{original}" (comparado à versão '
           '1.9.8.8). Em outros PCs pode variar.',
           'O primeiro início prepara os gráficos uma única vez. Isso pode levar de um a três minutos.',
           'Mensagens online, manchas de sangue, fantasmas e masmorras do cálice funcionam.',
           'Cooperativo e invasões funcionam, também com quem usa "{original}".',
           'Cooperativo contínuo e geração de quadros ainda não funcionam nela. Estão em "{original}".',
           'Ambos usam os mesmos saves. O launcher faz backup deles antes de cada início.',
           'Se algo der errado: jogue com "{original}" e nos avise com o botão "{report}".',
           'O motor novo precisa da versão 1.09 do jogo. Use "{original}".',
           'Antes do primeiro início da BETA',
           'O motor novo parou com um erro (código {code}).\n\n"{original}" inicia o port que você conhece. Por favor, '
           'avise-nos com o botão "{report}": ele salva o que aconteceu.',
           'Agora há dois botões. "{original}" é o port que você conhece: nada muda nele, e todas as outras formas de '
           'iniciar o jogo (Steam, atalhos) o usam. "{beta}" inicia um motor novo que ainda está em testes. Experimente '
           'e conte para nós, com o botão "{report}", como ele roda no seu PC.'],
    'fr': ['Nouveau moteur (bêta)', 'Le portage que vous connaissez',
           '« {beta} » lance le jeu avec un nouveau moteur. C’est une bêta : il est encore en test, et des problèmes '
           'peuvent survenir.',
           'Sur notre PC de test le moins puissant, il était environ 12 % plus rapide que «\xa0{original}\xa0» '
           '(comparé à la version 1.9.8.8). Cela varie selon le PC.',
           'Le premier lancement prépare les graphismes une seule fois. Cela peut prendre d’une à trois minutes.',
           'Les messages en ligne, les taches de sang, les fantômes et les donjons du calice fonctionnent.',
           'Coop et invasions fonctionnent, aussi avec les joueurs de «\xa0{original}\xa0».',
           'La coop continue et la génération d’images n’y fonctionnent pas encore. Elles sont dans '
           '«\xa0{original}\xa0».',
           'Les deux utilisent les mêmes sauvegardes. Le lanceur les copie avant chaque lancement.',
           'En cas de problème : jouez avec « {original} » et dites-le-nous avec le bouton « {report} ».',
           'Le nouveau moteur a besoin de la version 1.09 du jeu. Utilisez « {original} ».',
           'Avant le premier lancement de la BETA',
           'Le nouveau moteur s’est arrêté avec une erreur (code {code}).\n\n« {original} » lance le portage que vous '
           'connaissez. Dites-le-nous avec le bouton « {report} » : il enregistre ce qui s’est passé.',
           'Il y a maintenant deux boutons. « {original} » est le portage que vous connaissez : rien n’y change, et tous '
           'les autres moyens de lancer le jeu (Steam, raccourcis) l’utilisent. « {beta} » lance un nouveau moteur encore '
           'en test. Essayez-le et dites-nous avec le bouton « {report} » comment il tourne sur votre PC.'],
    'de': ['Neue Engine (Beta)', 'Der Port, den du kennst',
           '„{beta}“ startet das Spiel mit einer neuen Engine. Sie ist eine Beta: Sie wird noch getestet, und es kann '
           'etwas schiefgehen.',
           'Auf unserem schwächsten Test-PC war sie etwa 12 % schneller als „{original}“ (gemessen gegen Version '
           '1.9.8.8). Andere PCs können abweichen.',
           'Der erste Start bereitet die Grafik einmal vor. Das kann ein bis drei Minuten dauern.',
           'Online-Nachrichten, Blutflecken, Geister und Kelch-Dungeons funktionieren.',
           'Koop und Invasionen funktionieren, auch mit Spielern von „{original}“.',
           'Seamless-Koop und Frame Generation funktionieren darin noch nicht. Es gibt sie in „{original}“.',
           'Beide nutzen dieselben Spielstände. Der Launcher sichert sie vor jedem Start.',
           'Wenn etwas schiefgeht: Spiele mit „{original}“ und melde es uns mit dem Knopf „{report}“.',
           'Die neue Engine braucht Version 1.09 des Spiels. Bitte nutze „{original}“.',
           'Vor dem ersten Start der BETA',
           'Die neue Engine wurde mit einem Fehler beendet (Code {code}).\n\n„{original}“ startet den Port, den du '
           'kennst. Bitte melde es uns mit dem Knopf „{report}“: Er speichert, was passiert ist.',
           'Es gibt jetzt zwei Knöpfe. „{original}“ ist der Port, den du kennst: Daran ändert sich nichts, und jeder '
           'andere Weg ins Spiel (Steam, Verknüpfungen) nutzt ihn. „{beta}“ startet eine neue Engine, die noch getestet '
           'wird. Probiere sie aus und melde uns mit dem Knopf „{report}“, wie sie auf deinem PC läuft.'],
    'it': ['Motore nuovo (beta)', 'Il port che conosci',
           '"{beta}" avvia il gioco con un motore nuovo. È una beta: è ancora in prova e qualcosa può andare storto.',
           'Sul nostro PC di prova meno potente è stato circa il 12% più veloce di "{original}" (confrontato con la '
           'versione 1.9.8.8). Su altri PC può essere diverso.',
           'Il primo avvio prepara la grafica una sola volta. Può richiedere da uno a tre minuti.',
           'Messaggi online, macchie di sangue, fantasmi e dungeon del calice funzionano.',
           'Cooperativa e invasioni funzionano, anche con chi usa "{original}".',
           'Coop continua e generazione di fotogrammi non funzionano ancora. Si trovano in "{original}".',
           'Entrambi usano gli stessi salvataggi. Il launcher ne fa un backup prima di ogni avvio.',
           'Se qualcosa va storto: gioca con "{original}" e faccelo sapere con il pulsante "{report}".',
           'Il motore nuovo richiede la versione 1.09 del gioco. Usa "{original}".',
           'Prima del primo avvio della BETA',
           'Il motore nuovo si è chiuso con un errore (codice {code}).\n\n"{original}" avvia il port che conosci. Faccelo '
           'sapere con il pulsante "{report}": salva quello che è successo.',
           'Ora ci sono due pulsanti. "{original}" è il port che conosci: non cambia nulla, e tutti gli altri modi di '
           'avviare il gioco (Steam, collegamenti) lo usano. "{beta}" avvia un motore nuovo ancora in prova. Provalo e '
           'facci sapere con il pulsante "{report}" come gira sul tuo PC.'],
    'pl': ['Nowy silnik (beta)', 'Port, który znasz',
           '„{beta}” uruchamia grę na nowym silniku. To beta: silnik jest wciąż testowany i coś może pójść nie tak.',
           'Na naszym najsłabszym komputerze był o około 12% szybszy niż „{original}” (w porównaniu z wersją '
           '1.9.8.8). Na innych może być inaczej.',
           'Pierwsze uruchomienie jednorazowo przygotowuje grafikę. Może to potrwać od jednej do trzech minut.',
           'Wiadomości online, plamy krwi, duchy i lochy kielicha działają.',
           'Kooperacja i inwazje działają, także z grającymi przez „{original}”.',
           'Płynna kooperacja i generowanie klatek jeszcze w niej nie działają. Są w „{original}”.',
           'Oba używają tych samych zapisów. Launcher tworzy ich kopię przed każdym uruchomieniem.',
           'Jeśli coś pójdzie nie tak: graj przez „{original}” i daj nam znać przyciskiem „{report}”.',
           'Nowy silnik wymaga wersji 1.09 gry. Użyj „{original}”.',
           'Przed pierwszym uruchomieniem BETA',
           'Nowy silnik zakończył działanie z błędem (kod {code}).\n\n„{original}” uruchamia port, który znasz. Daj nam '
           'znać przyciskiem „{report}”: zapisuje on, co się stało.',
           'Są teraz dwa przyciski. „{original}” to port, który znasz: nic się w nim nie zmienia, a wszystkie inne '
           'sposoby uruchamiania gry (Steam, skróty) używają właśnie jego. „{beta}” uruchamia nowy silnik, który jest '
           'jeszcze testowany. Wypróbuj go i daj nam znać przyciskiem „{report}”, jak działa na twoim komputerze.'],
    'tr': ['Yeni motor (beta)', 'Bildiğin port',
           '"{beta}" oyunu yeni bir motorla başlatır. Bu bir beta: hâlâ test ediliyor ve bir şeyler ters gidebilir.',
           'En zayıf test bilgisayarımızda "{original}" ile (sürüm 1.9.8.8) karşılaştırıldığında yaklaşık %12 daha '
           'hızlıydı. Diğer bilgisayarlarda farklı olabilir.',
           'İlk başlatma grafikleri bir kez hazırlar. Bu bir ila üç dakika sürebilir.',
           'Çevrim içi mesajlar, kan lekeleri, hayaletler ve kadeh zindanları çalışır.',
           'Ortak oyun ve istilalar çalışır, "{original}" oyuncularıyla da.',
           'Kesintisiz ortak oyun ve kare oluşturma henüz burada çalışmıyor. Bunlar "{original}" içinde.',
           'İkisi de aynı kayıtları kullanır. Başlatıcı her başlatmadan önce onları yedekler.',
           'Bir şeyler ters giderse: "{original}" ile oyna ve "{report}" düğmesiyle bize bildir.',
           'Yeni motor için oyunun 1.09 sürümü gerekir. Lütfen "{original}" düğmesini kullan.',
           'BETA ilk kez başlatılmadan önce',
           'Yeni motor bir hatayla durdu (kod {code}).\n\n"{original}" bildiğin portu başlatır. Lütfen "{report}" '
           'düğmesiyle bize bildir: ne olduğunu kaydeder.',
           'Artık iki düğme var. "{original}" bildiğin port: onda hiçbir şey değişmez ve oyunu başlatmanın diğer tüm '
           'yolları (Steam, kısayollar) onu kullanır. "{beta}" hâlâ test edilen yeni bir motoru başlatır. Dene ve '
           'bilgisayarında nasıl çalıştığını "{report}" düğmesiyle bize bildir.'],
    'zh': ['新引擎（测试版）', '你熟悉的移植版',
           '“{beta}”使用新引擎启动游戏。这是测试版：仍在测试中，可能会出现问题。',
           '在我们配置最低的测试电脑上，它比“{original}”快约 12%（与 1.9.8.8 版本对比）。其他电脑上的情况可能不同。',
           '首次启动时会准备一次图形，这可能需要一到三分钟。',
           '在线留言、血迹、幽灵和圣杯迷宫均可使用。',
           '支持合作与入侵，也能与“{original}”的玩家一起游玩。',
           '无缝合作和帧生成暂时还不能使用。它们在“{original}”中。',
           '两者使用相同的存档。启动器会在每次启动前备份存档。',
           '如果出现问题：请用“{original}”游玩，并通过“{report}”按钮告诉我们。',
           '新引擎需要 1.09 版本的游戏。请使用“{original}”。',
           '首次启动 BETA 之前',
           '新引擎因错误而停止（代码 {code}）。\n\n“{original}”会启动你熟悉的移植版。请通过“{report}”按钮告诉我们：'
           '它会保存发生的情况。',
           '现在有两个按钮。“{original}”是你熟悉的移植版：它没有任何变化，其他启动方式（Steam、快捷方式）也都使用它。'
           '“{beta}”会启动仍在测试中的新引擎。请试一试，并通过“{report}”按钮告诉我们它在你的电脑上运行得如何。'],
    'ja': ['新エンジン（ベータ）', 'いつもの移植版',
           '「{beta}」は新しいエンジンでゲームを起動します。ベータ版です。まだテスト中のため、問題が起きることがあります。',
           '最も性能の低いテスト用 PC では「{original}」より約 12% 速く動きました（1.9.8.8 版との比較）。ほかの PC では異なる場合があります。',
           '初回の起動時に一度だけグラフィックを準備します。1～3 分かかることがあります。',
           'オンラインのメッセージ、血痕、幻影、聖杯ダンジョンは使えます。',
           '協力プレイと侵入もできます。「{original}」の人とも一緒に遊べます。',
           'シームレス協力とフレーム生成はまだ使えません。「{original}」で使えます。',
           'どちらも同じセーブデータを使います。ランチャーは起動のたびにバックアップします。',
           '問題が起きたら「{original}」でプレイし、「{report}」ボタンで知らせてください。',
           '新しいエンジンにはゲームのバージョン 1.09 が必要です。「{original}」を使ってください。',
           'BETA の初回起動前',
           '新しいエンジンがエラーで停止しました（コード {code}）。\n\n「{original}」でいつもの移植版を起動できます。'
           '「{report}」ボタンで知らせてください。何が起きたかが保存されます。',
           'ボタンが 2 つになりました。「{original}」はいつもの移植版です。何も変わらず、ほかの起動方法（Steam、'
           'ショートカット）もこちらを使います。「{beta}」はまだテスト中の新しいエンジンを起動します。試してみて、お使いの '
           'PC での動作を「{report}」ボタンで知らせてください。'],
    'ko': ['새 엔진 (베타)', '익숙한 포트',
           '"{beta}"는 새 엔진으로 게임을 시작합니다. 베타 버전으로 아직 테스트 중이며 문제가 생길 수 있습니다.',
           '가장 사양이 낮은 테스트 PC에서는 "{original}"보다 약 12% 빨랐습니다(1.9.8.8 버전과 비교). 다른 PC에서는 다를 수 있습니다.',
           '처음 시작할 때 그래픽을 한 번 준비합니다. 1~3분이 걸릴 수 있습니다.',
           '온라인 메시지, 혈흔, 유령, 성배 던전은 작동합니다.',
           '협동과 침입이 작동하며, "{original}" 플레이어와도 함께할 수 있습니다.',
           '끊김 없는 협동과 프레임 생성은 아직 작동하지 않습니다. "{original}"에 있습니다.',
           '둘 다 같은 세이브를 사용합니다. 런처는 시작할 때마다 세이브를 백업합니다.',
           '문제가 생기면 "{original}"로 플레이하고 "{report}" 버튼으로 알려 주세요.',
           '새 엔진에는 게임 버전 1.09가 필요합니다. "{original}"을 사용해 주세요.',
           'BETA를 처음 시작하기 전',
           '새 엔진이 오류로 중지되었습니다 (코드 {code}).\n\n"{original}"은 익숙한 포트를 시작합니다. "{report}" 버튼으로 '
           '알려 주세요. 무슨 일이 있었는지 저장됩니다.',
           '이제 버튼이 두 개입니다. "{original}"은 익숙한 포트로, 바뀌는 것이 없으며 다른 모든 실행 방법(Steam, 바로 '
           '가기)도 이것을 사용합니다. "{beta}"는 아직 테스트 중인 새 엔진을 시작합니다. 사용해 보고 PC에서 어떻게 '
           '실행되는지 "{report}" 버튼으로 알려 주세요.'],
}

for _language, _texts in TEXTS.items():
    assert len(_texts) == len(KEYS), (_language, len(_texts), len(KEYS))
    bbport_lang.EXTRA_TRANSLATIONS.setdefault(_language, {}).update(zip(KEYS, _texts))
