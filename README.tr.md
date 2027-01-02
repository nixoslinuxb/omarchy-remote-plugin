# Phone Remote for Omarchy

Android telefonunuzu [Omarchy](https://omarchy.org) çalışan bilgisayarınız için
bir kumandaya dönüştürün: medya, dokunmatik yüzey, klavye, pano, dosyalar ve
telefonunuzun mesajlaşma bildirimleri — hepsi kendi Wi-Fi ağınız üzerinden,
bulut hesabı olmadan.

Bar widget'ı bilgisayarda küçük bir HTTPS servisi başlatır ve bir eşleştirme QR
kodu gösterir. Eşlik eden Android uygulaması onu bir kez tarar ve bilgisayar
yeniden başlayana kadar eşleşmeyi korur.

**Türkçe** · [English](README.md)

- Eşlik eden uygulama: [nixoslinuxb/omarchy-remote-android](https://github.com/nixoslinuxb/omarchy-remote-android)
- Omarchy 4.x / Quickshell (Wayland) üzerinde test edildi
- Her şey açık kaynak (MIT); telemetri yok, harici sunucu yok

<p align="center">
  <img src="screenshots/mirror-demo.gif" width="28%" alt="Telefonu canlı yansıtan ayna penceresi" />
  <img src="screenshots/trackpad.jpg" width="16%" alt="Dokunmatik yüzey sayfası" />
  <img src="screenshots/trackpad-keyboard.jpg" width="16%" alt="Telefon klavyesi açık dokunmatik yüzey" />
  <img src="screenshots/shortcuts.jpg" width="16%" alt="Her Omarchy tuş ataması, aranabilir" />
  <img src="screenshots/browser-chords.jpg" width="16%" alt="Tarayıcı kısayolları" />
  <img src="screenshots/terminal.jpg" width="16%" alt="Terminal sayfası" />
</p>

Bilgisayarda canlı ayna penceresi (telefonun Ayarlar'ında kaydırma, sonra bildirim
gölgesini açma), ardından telefon uygulaması: dokunmatik yüzey, telefon klavyesi
açık dokunmatik yüzey, arama kutulu tüm Omarchy tuş atamaları, uygulama içi
tarayıcı kısayolları ve terminal sayfası. Ayna, telefonun ekranını eşleşmiş
bağlantı üzerinden yayınlar — adb yok, scrcpy yok.

## Özellikler

- **Medya**: oynat/duraklat, sonraki/önceki, sarma, ses, sustur, albüm kapağı ve
  oynatıcı/sekme seçici. Bar widget'ı ve telefon tek servisi paylaşır. Bir şey
  çalarken telefonun medya sayfası sabit kapağın yerine **oynatıcı penceresinin
  canlı videosunu** gösterebilir: medya sayfası açıkken telefon, bilgisayardan
  seçili oynatıcıyı gösteren pencereyi yayınlamasını ister (Hyprland'in pencere
  listesiyle başlık/uygulama eşleşmesi), `gpu-screen-recorder` ile yakalanır ve
  ffmpeg ile telefonun donanım kod çözücüsü için H.264 + AAC'ye dönüştürülür.
  **Bilgisayarın kullanıcısı izin vermeden hiçbir şey yakalanmaz**: telefonun
  isteği ekranda (tam ekran oyunların ve videoların üzerinde de görünür kalır;
  bar paneli orada gizlidir) ve bar panelinde telefonun ve videonun adını taşıyan
  bir katman kartı olarak belirir; yalnız **Allow** yakalamayı başlatır (veya
  terminalden `omarchy-remote live-allow --device <telefon>`). Her abone ayrı
  onaylanır ve onay adı geçen pencereye bağlıdır — kullanıcı yanıtlayana kadar
  video değiştiyse telefon yeniden sormalıdır. **Yakalama o pencereye bağlı
  kalır**: teslim, birleştiricinin yakalanan bölgede hâlâ yalnız onaylı pencereyi
  gösterdiğine bağlıdır. Hyprland'in olay soketi masaüstünde bir şey değişir
  değişmez (çalışma alanı değişimi, odak, taşıma, tam ekran, açma/kapama) teslimi
  duraklatır; doğrulayıcı sonra oturumun kilitli olmadığını, onaylı pencerenin hâlâ
  eşlenmiş, etkin çalışma alanında olduğunu, bölgesinin üzerinde başka pencere
  yığılmadığını ve üzerinde görünür bir katman-shell yüzeyi (bildirim, bar
  açılır penceresi, …) olmadığını denetler. Oturum-kilit durumu taze bir monitör
  sorgusundan gelir (Hyprland etkin kilidi `solitaryBlockedBy` içinde `LOCK`
  olarak bildirir, `omarchy-hyprland-session-locked` ile aynı kanıt; Hyprland 0.57
  bu alanı tam ekran pencere solitary iken `null` gönderir, Omarchy'nin kendi
  betiği gibi "engel yok" okunur, böylece tam ekrana geçmek yayını duraklatmak
  yerine sürdürür; kilitli veya okunamayan durum kuyruktaki kareleri duraklatıp
  atar, onay/devam taze kilitsiz kanıt ister). Pencere hâlâ görünüyorsa (tam ekran
  açma, taşıma veya boyutlandırma) yakalama o pencerenin yeni bölgesinde yeniden
  başlar ve telefonlar taze yayınla devam eder; gizlenmiş, örtülmüş veya başka
  çalışma alanındaysa yakalama durdurulur, böylece ilgisiz hiçbir şey kodlanıp
  gönderilmez ve pencere yeniden görünür olunca devam eder. Katman kanıtı
  fail-closed'dır: sıfır olmayan çıkış, boş çıktı, geçersiz JSON, yakalama
  monitörü için eksik/bozuk giriş veya bozuk yüzey yakalamayı duraklatılmış tutar.
  Telefon bu sırada "Live view paused" gösterir. Uygulama sesi yalnız onaylı
  pencere uygulamanın tek görünür penceresiyse eklenir. **Birkaç telefon aynı anda
  izleyebilir**: pencere bir kez yakalanır ve her onaylı telefona kendi kuyruğuyla
  dağıtılır; her keyframe'in önünde SPS/PPS tekrarlanır, böylece geç katılan
  telefon bir keyframe aralığı içinde başlar. Medya sayfasından çıkmak veya
  uygulamayı arka plana atmak o telefonu kaldırır; son telefon çıkınca yakalama
  durur. Hiçbir şey çalmıyorsa, onay reddedilmiş/süresi dolmuşsa veya oynatıcı
  penceresi ekranda görünmüyorsa telefon kapak resmini göstermeye devam eder.
- **Ayna (mirror)**: telefonun ekranını kendi penceresinde gösterir ve bu
  bilgisayarın faresi ve klavyesiyle sürer — tıkla dokun, basılı tut **uzun bas**,
  sürükle kaydır, yaz yaz. USB, adb ve scrcpy yok: telefon kendi ekranını donanım
  H.265 kodlayıcısıyla yakalar, aynı eşleşmiş TLS bağlantısı üzerinden gönderir
  ve bilgisayarın girdisini erişilebilirlik servisiyle uygular. Pencere ffmpeg'de
  GPU varsa (cuda veya vaapi) GPU'da çözer. Pencerede: **ses** görüntüyle çalar
  (Android 10+, uygulama yakalamaya izin verirse); yuvarlak düğme veya **Ctrl+R**
  `~/Videos/Phone Mirror/` içine video ve sesli tek bir MP4 **kaydeder**; ⇄ düğmesi
  telefonun **ekranı** ile **kamerasi** arasında geçer; **Ekran kapalı** (veya
  **Ctrl+O**) ayna sürerken telefonun ekran panelini kapatır, scrcpy'nin
  turn-screen-off gibi; pencereye **dosya bırakmak** Nautilus öğesinin kullandığı
  aynı giden kutusu üzerinden telefon için kuyruğa alır. Sağ tık **Geri**, orta tık
  **Ana ekran**; klavye ayrıca odaklı metin alanına yön tuşları, Tab, Delete,
  Home/End, Page Up/Down ve Ctrl+C/X/V/A (kopyala, kes, yapıştır, tümünü seç)
  gönderir, Shift seçimi genişletir. Çift dokunma iki hızlı dokunuştur, telefon
  kendisi tanır. Ayna açıkken **pano iki yönde eşitlenir** (hassas işaretli klipler
  atlanır; `OMARCHY_MIRROR_CLIPBOARD=0` kapatır).
- **Ayna gecikmesi**: yayın en kısa yol için ayarlanır — serviste TCP_NODELAY,
  saniyelerce tamponlamak yerine telefonu geri baskılayan kısa sunucu kuyruğu (12
  parça, 100 ms'nin çok altında), ~16 KiB yükleme partileri, düşük gecikme
  özelliği ilan eden ve gerçek zamanlı/çalışma hızı ipuçları ile B-kare olmadan
  seçilen kodlayıcı ve kodlayıcıyı **asla bloklamayan** sınırlı telefon kuyruğu:
  bağlantı geri kalınca birikimi atar, kodlayıcıdan keyframe ister ve o IDR'den
  devam eder (boşluktan sonraki P-kareler görüntüyü dondurmak yerine atılır).
  İzleyici bağlanınca ve kod çözücü hatalarından sonra keyframe ister, yalnız en
  yeni çözülen kareyi tutar ve yoklama zamanlayıcısı yerine birleştiricinin kare
  saatinde (vsync) çizer. Köşedeki küçük HUD gösterilen kare hızını ve ölçülen
  girdi-görüntü gecikmesini gösterir; yazılan karakter dizileri ve göreli fare
  hareketleri tek olaya birleştirilir, böylece her tuş veya imleç hareketi için
  gidiş-dönüş beklenmez.
- **Ayna uyarlanabilir kalite ve kodek**: istenen fps/bitrate bir tavandır.
  Bağlantı yetişemezse (telefon tarafındaki kare kuyruğu 10 sn içinde üç kez
  taşarsa) telefon üçte bir düşer, kodlayıcısını yeniden kurar ve yayın başlığını
  düşük oranla yeniden başlatır; 30 sn sakinlikten sonra geri çıkar.
  `omarchy-mirror --codec auto|hevc|h264|av1` video kodeğini seçer (auto önce
  HEVC, sonra AV1, sonra H.264, önce donanım).
- **Ayna hızlı girdi (isteğe bağlı, adb gerekir)**: erişilebilirlik girdisi
  mutlak dokunuşlar ve sınırlı bir klavyedir. Ayna penceresindeki **Fast** düğmesi
  (veya `omarchy-mirror --fast-input`) ile bilgisayar adb üzerinden telefonda küçük
  bir yardımcı başlatır — `tools/UhidServer.java`, bu bilgisayarda `javac` ve
  Android SDK `d8` ile önbelleğe derlenen bir dex'e çevrilir (depoda ön-derlenmiş
  ikili yoktur, böylece telefonda çalışan kod bu depodaki incelenmiş kaynaktır),
  shell kullanıcısı olarak çalışır — bu yardımcı `/dev/uhid` üzerinden **sanal HID
  fare ve klavye** oluşturur
  ve telefonun loopback'inde tek kullanımlık bir token ile dinler. Telefon
  uygulaması ona bağlanır ve ayna penceresi ekran-oranlı dokunuşlar yerine
  **göreli fare hareketi, beş düğmenin tümü, hover, tekerlek ve gerçek HID tuş
  kodları** (değiştiriciler, tuş tekrarı, kısayollar, oyunlar) gönderir; imleç
  kenarda pencerenin merkezine sarılır, böylece uzun hareketler devam eder. Bu,
  **kablosuz hata ayıklama** (veya USB adb) ve telefonun `adb devices -l` içinde
  modeliyle eşleşmesini gerektirir (`OMARCHY_ADB_SERIAL` geçersiz kılar); adb
  yoksa düğme nedenini söyler ve erişilebilirlik yolu kullanılmaya devam eder.
  Dex'i derlemek için bir JDK (`javac`) ve Android SDK
  (`platforms/android-*/android.jar` + `build-tools/*/d8`; `ANDROID_HOME`,
  `~/sdk`, … üzerinden bulunur) gerekir; bunlar yoksa düğme nedenini söyler.
  Yardımcı, hızlı girdi kapatılınca veya ayna bitince durdurulur ve yalnız ayna
  açıkken çalışır.
- **Ayna kamera çevirme**: kamera modunda **Flip** düğmesi (veya
  `omarchy-mirror --flip`) arka ve ön kamera arasında geçirir; yeni başlık ön
  kameranın yönünü ve aynalamasını taşır. Video kod çözücü varsayılan probing
  kullanır (CUDA kod çözücüyle küçük bir probesize, yeni keyframe ile başlayan bir
  yayını — flip sonrası ön kamera — bir kare çözüp takıyordu) ve sunucu, yayın
  değiştirilirken gelen bir parçayı ölmekte olan bağlantıya yazmak yerine kuyruğa
  geri verir, böylece yeni kod çözücü her zaman keyframe'iyle başlar.
- **Ayna gecikme ölçümü**: `omarchy-mirror --bench SECONDS` ayna penceresinden
  yerel kontrol soketi üzerinden 250 ms'de bir zararsız yoklama olayı göndermesini
  ister ve ölçülen girdi-görüntü gecikmesini örnekler (HUD,
  `$XDG_RUNTIME_DIR/omarchy-remote/mirror-metrics.json` içine yazılır); medyan,
  ortalama, p95 ve minimum yazdırır; `omarchy-mirror --stats` anlık durumu, kodeği,
  fps ve gecikmeyi yazdırır.
- **Kısayollar ve yazma**: telefon her Omarchy tuş atamasını listeler ve bu
  bilgisayarda çalıştırır; ayrıca Ctrl+W veya Ctrl+Tab gibi uygulama içi
  kısayolları `wtype` ile odaklı pencereye gönderebilir.
- **Dokunmatik yüzey**: telefon bu bilgisayarın imlecini birebir hareket ettirir ve
  sol / orta / sağ tık gönderir. Yüzeyde bir parmağı basılı tutup ikinciyi yukarı
  veya aşağı sürüklemek sanal bir fare tekerleğiyle kaydırır.
- **Bildirim aktarımı**: telefonun mesajlaşma bildirimleri sağ üstte kart olarak
  görünür; **Reply** ve **Mark read** yalnız bildirim gerçekten ilgili eylemi
  sunduğunda çıkar. Takvim hatırlatıcıları ve diğer konuşma olmayan kartlarda
  düğme yoktur. Zil simgesi aktarımı susturur.
- **Pano, iki yönlü**: bu bilgisayarın Wayland panosuna yapıştırın ve bu
  bilgisayarın panosunu telefon için yayınlayın. Yapıştır simgesi aktarım başarılı
  olunca onay işaretine döner ve panel bir sonraki açılışta normal hâline gelir.
- **Dosyalar ve klasörler**: telefon yüklemeleri `~/Documents/omarchy-remote/`
  altına düşer; seçilen klasörler (birden çok) klasör ağacını onun altında korur.
  İsteğe bağlı Folio alt menüsü **Share → Send to Phone → <telefon>**, Nautilus
  öğesi veya `omarchy-remote send` seçtiğiniz telefon için dosyaları **veya tüm
  klasörleri** kuyruğa alır; telefon onları aynı klasör yapısıyla
  `Downloads/OmarchyRemote/` altına kaydeder. İki yönde de boyut sınırı yoktur.
  Tepsi aktarımın iki ucunu bildirir: dosyalar kuyruğa alınınca bir toast ve
  telefon dosyayı depolamasına yazdığını onaylayınca **File delivered to phone**.
  Telefon eşleşen bir Android bildirimi gösterir, böylece biten aktarım uygulama
  arka plandayken de görünür.
- **Çoklu telefon**: her telefon eşleşince kendi token'ını alır; böylece birkaç
  telefon aynı anda eşleşir ve her biri yalnız kendi panosunu, dosya kuyruğunu ve
  bildirim kartlarını görür. Bar kimin eşleştiğini ve kimin çevrimiçi olduğunu
  listeler. Yalnız bir cihaz kimliği başka bir telefonun token'ını okumak veya
  değiştirmek için asla yetmez: sunulan token kendi cihazını tanımlar, kimin
  kimliği iddia edilmiş olursa olsun; token'sız bir istek kendine yeni bir kimlik
  alır. QR ekranına düşüp yeniden tarayan telefon böylece kimliğini korur, kopya
  olarak görünmez.
- **Telefonlar arası paylaşım**: bir telefondan panonuzu, dosyalarınızı veya
  klasörlerinizi başka bir eşleşmiş telefona verebilirsiniz. Birden fazla telefon
  çevrimiçiyse **Send clipboard**, **Send files** ve **Send folders** paylaşımın
  hangi cihaza gideceğini sorar — bilgisayarın kendisi mi, bağlı telefonlardan biri
  mi. İki yol vardır: bilgisayar paylaşımı aktarabilir veya gönderen, bir telefonun
  satırındaki şimşek simgesine dokunarak (her iki telefonun dinleyicisi açıksa)
  doğrudan o telefona (P2P) gönderebilir; bilgisayar yalnız onları tanıştırır
  (adres, sertifika pini ve tek kullanımlık token) ve baytları asla taşımaz.
  Token doğrulamada atomik olarak tüketilir, her iki telefon o anda hâlâ
  eşleşmiş olmalıdır ve iki telefondan biri eşleşmeden çıkarsa onun uç noktası ve
  ona adını veren tüm bekleyen tanıştırmalar düşürülür. Paylaşılan pano metni bir
  **tekliftir**: hedef telefon kimin gönderdiğini gösterir ve ancak kabul edilince
  panosuna yazar, böylece eşleşmiş bir gönderen kimsenin panosunu sessizce
  değiştiremez. Paylaşılan dosya hedefin giden kutusunda bekler (aktarım) veya
  doğrudan `Downloads/OmarchyRemote/` içine akar (doğrudan). Aktarılan telefon-
  telefon aktarımları sınırlıdır (dosya başına en çok 1 GiB, alıcı başına 2 GiB /
  200 dosya kuyruk); bilgisayarın kendisinin gönderdiği dosyalar sınırsız kalır.
  Bir telefon yalnız kendi panosunu, dosya kuyruğunu ve bildirim kartlarını görür.
- **Bağlı klasör olarak telefonlar**: her eşleşmiş telefon Folio kenar
  çubuğunda **Phones** altında (ve dosya yöneticisinde `~/Phones/<telefon>`
  olarak) görünür. Birini açmak telefonun paylaşılan depolamasını FUSE üzerinden
  salt okunur bağlar (`omarchy-phone-fuse`, `omarchy-remote phone-mount --device
  <telefon>` veya eklentinin `open` komutuyla başlatılır), böylece klasörleri bağlı
  her sürücü gibi gezilebilir, önizlenebilir ve bilgisayara kopyalanabilir — bir
  dosya veya tüm klasör ağacı `cp -r`, sürükle-bırak veya Folio'nun kendi kopyasıyla.
  Bir dosya veya klasörü **bilgisayardan görüntülediğiniz telefon klasörüne
  kopyalamak** da çalışır: Folio'ya yapıştırın/bırakın veya bağlantı noktasına `cp`
  edin, telefonda o klasöre düşer (telefon gizli bir geçici dosyaya yazar ve
  yerine taşır, böylece kesilen kopya yarım dosya bırakmaz). Bağlantı üzerinde
  silme, yeniden adlandırma ve klasör oluşturma telefonun depolamasında işler.
  Bağlantı, telefonun TLS dinleyicisiyle pinli sertifika üzerinden konuşur ve
  telefon eşleşmeden çıkarılınca, servis durunca veya oturum bitince ayrılır.
  Android'in ayırdığı klasörler (`Android/data`, …) izin reddedildi görünür ve
  yazılamaz. `fuse3` gerekir (Omarchy'de zaten var).
- **Telefon dosyaları**: bardaki her çevrimiçi telefonun satırında bir **files**
  düğmesi vardır (ve `omarchy-remote files --device <telefon>` terminalden aynısını
  yapar). Telefonun paylaşılan depolamasını gezen bir pencere açar — boyut ve
  tarihli klasörler ve dosyalar — ve seçtiklerinizi aynı klasör yoluyla
  `~/Downloads/Phone Files/<telefon>/` altına kopyalar. Tek bir dosya veya tüm bir
  klasör tek tıkla kaydedilebilir ya da birkaç satır işaretlenip **Save selected**
  denebilir; hedef **Change…** ile değiştirilir. Telefonun `DCIM`, `Download`,
  `Documents` ve diğer paylaşılan klasörleri en üst düzeyde görünür; gizli adlar
  atlanır ve klasör listesi 2000 girişle sınırlanır (uzun klasör kopyaları 20000
  klasörden sonra durur). Gezinme trafiği doğrudan telefonun bu bilgisayarın
  verdiği sertifikaya pinlenmiş kendi TLS dinleyicisine gider; masaüstü uygulaması
  yalnız yerel istemcinin isteyebileceği ve telefon eşleşmeden çıkarılınca iptal
  edilen kısa ömürlü bir gezinme token'ı alır. Pencerenin başlığında iki düğme
  daha vardır: **dosyaları buraya kopyala** ve **klasörü buraya kopyala**; bunlar
  bu bilgisayardan o an gösterilen telefon klasörüne kopyalar. Telefonda dosya
  paylaşmak Android'in **tüm dosyalara erişim** iznini gerektirir, uygulamanın
  **Share phone files** kartından açılır; o zamana kadar telefon izin hatasıyla
  reddeder ve bir bildirim gösterir. Dosya uç noktalarını yalnız eşleşmiş bilgisayar
  kullanabilir (telefon-telefon paylaşımı pano ve Downloads teslim yollarında kalır).
- **Pil ve telefonu bulma**: bar her çevrimiçi telefonun pilini (şarj işaretiyle)
  gösterir ve her telefon için bir **ring** düğmesi vardır; `omarchy-remote ring
  --device <telefon>` terminalden aynısını yapar. Telefon en fazla bir dakika çalar
  ve titreşir, bildiriminde Stop eylemi vardır.
- **Oyun ikinci ekranı**: tam ekran bir oyun başlayınca (Steam, Epic/Heroic, yerel
  oyunlar — etkin çalışma alanındaki tarayıcı, video oynatıcı, terminal ve
  başlatıcılar dışındaki herhangi bir tam ekran pencere), telefon kendiliğinden
  ikinci ekrana geçer: canlı **FPS**, **CPU / GPU / RAM / disk** kullanımı ve
  sıcaklıklar (hwmon + `nvidia-smi`) ve bilgisayarın ses sürgüsü; simgeleri uzun
  basınca susturur. `GET /api/state` çalışan oyunu, `GET /api/game` canlı
  istatistikleri verir. FPS, **rusthud**'un paylaşımlı kare ringinden okunur
  (`$XDG_RUNTIME_DIR/rusthud` altındaki `fps-<pid>.bin` veya Steam Linux Runtime /
  umu gibi `/run/user` paylaşmayan konteynerlerdeki oyunlar için `~/.cache/rusthud`).
  rusthud küçük bir Rust oyun katmanıdır: Vulkan implicit layer'ı
  (`~/.local/share/rusthud/libvulkan_rusthud.so`, 32-bit için `rusthud.x86_64.json`
  / `rusthud.x86.json` manifestleri, ayrıca
  `/usr/share/vulkan/implicit_layer.d`) ve OpenGL shim'i (`librusthud_gl.so`,
  `rusthud run` veya `LD_PRELOAD`) oyunun kendi sürecinde present'ları sayar. FPS
  kurulumu **isteğe bağlıdır**: `omarchy-remote fps on` açar
  (`~/.local/state/omarchy-remote/settings.json` içinde saklanır) ve servis sonra
  `~/.config/hypr/autostart.lua` dosyasına işaretli bir blok (atomik, geçici
  dosyayla), `~/.config/environment.d/90-omarchy-remote-fps.conf` yazar ve çalışan
  oturuma `RUSTHUD=1` ihraç eder (`systemctl --user set-environment`).
  `omarchy-remote fps off` (veya rusthud'u kaldırmak) tam olarak o işaretleri
  yeniden siler, böylece arkadan hiçbir şey rusthud'u etkinleştirmez. Bu eklentinin
  önceki bir sürümünün kurduğu gizli kullanıcı MangoHud günlükçüsü yalnız bu
  eklentinin kendi işaretini taşıyan dosyalar silinerek temizlenir; kullanıcının
  kendi MangoHud kurulumu, `~/.local/share/MangoHud` veri dizini ve herhangi bir
  sistem MangoHud paketi rahat bırakılır. Vulkan oyunları (her Steam/Proton başlığı
  dahil) sonra başlatma seçeneği istemez; yalnız OpenGL oyunları `rusthud run --
  %command%` (veya `RUSTHUD=1 LD_PRELOAD=~/.local/share/rusthud/librusthud_gl.so`)
  ile başlatılır. İsteğe bağlı kurulum olmadan da FPS kartı kendiniz `rusthud
  %command%` veya `RUSTHUD=1` ile başlattığınız oyun için çalışır; oturum geneli
  kurulum yalnız `omarchy-remote fps on` bekler. Yalnız oyun penceresinin kendi
  süreç ağacının kare ringi okunur, böylece tarayıcı veya video oynatıcı oyun
  olarak bildirilemez. rusthud yoksa FPS kartı `—` gösterir.
- **Telefonda bar widget'ları**: telefonun **Bar** sayfası (kumanda sayfasındaki
  ızgara düğmesi) bu bilgisayarın Omarchy barındaki widget'ları bar sırasıyla
  gösterir — Hava durumu, Sistem istatistikleri, Dünya saatleri, Saat, Çalışma
  alanları, Ses, Ağ, Bluetooth, Güç, Monitörler, Klavye düzeni ve Güncellemeler —
  her biri `GET /api/bar` (canlı özetli liste), `GET /api/bar/<id>` (widget
  ayrıntısı) ve `POST /api/bar/<id>/action` (çalışma alanı değiştir, ses değiştir,
  Bluetooth bağlan/kes ve radyo, kablolu/kablosuz bağlantı seçimi, Wi-Fi katılma,
  varsayılan ses çıkışı, Omarchy güncellemesini başlat) ile desteklenen yerel,
  animasyonlu, SVG simgeli sayfa olarak. Düzen ve ayarlar
  `~/.config/omarchy/shell.json` dosyasından gelir; yalnız bu eklentinin anladığı
  widget'lar listelenir. Bilgisayarın ekranındaki hiçbir şey yayınlanmaz: telefon
  sayfalarını JSON'dan kendisi çizer. Sayfaların içinde: **Workspaces** bilgisayarı
  değiştirir (numaralı sekmeler 1, 2, 3 …, önceki/sonraki; sayfa ayrıca açık
  pencereleri uygulama simgeleriyle listeler ve birini bir çalışma alanı numarasına
  sürükleyip bırakmak pencereyi oraya taşır, `POST /api/bar/omarchy.workspaces/action`
  `{"action":"move","address":…,"workspace":N}`, simgeler
  `GET /api/bar/omarchy.workspaces/icon?class=…`), **Audio** çıkış cihazlarını
  listeler ve varsayılan sink'i seçtirir, **Bluetooth** radyoyu açar/kapatır ve
  eşleşmiş cihazları bağlar/keser, **Network** indirme/yükleme hızlarını ve ağ
  geçidine ping'i, kayıtlı kablolu/kablosuz bağlantıları (dokununca etkinleşir),
  bağlı cihazları ve yakındaki Wi-Fi ağlarını gösterir (dokununca katılır, şifreli
  olanlar için parola alanı; parola D-Bus üzerinden NetworkManager'a gider, asla
  süreç argüman listesine girmez) ve **Updates** bilgisayarda yüzen bir terminalde
  `omarchy-update` başlatır veya yeniden denetler. **Monitors** parlaklığı, ölçeği,
  yenileme hızını ve masaüstü yazı boyutunu (shell, GTK uygulamaları ve terminaller)
  Omarchy'nin kendi araçlarıyla ayarlar (`omarchy-brightness-display`,
  `omarchy-hyprland-monitor-scaling`, `omarchy-hyprland-monitor-resolution`,
  `omarchy-display-text-size`). **Agents** Omarchy'nin topladığı yapay zeka ajanı
  kullanımını gösterir (`~/.local/state/omarchy/agents/usage`: hazır ajanlar,
  bugünün istem ve token sayıları, sıfırlanma zamanlı hız sınırı çubukları, en çok
  kullanılan modeller). **Apps** `~/.local/share/applications` ve
  `/usr/share/applications` içindeki masaüstü girdilerini kendi simgeleriyle
  listeler (`GET /api/bar/omarchy.menu/icon?id=<app>` girdinin `Icon=` değerini
  simge temalarında çözer, varsa SVG'yi `rsvg-convert` ile rasterleştirir) ve
  birini bilgisayarda `gtk-launch` ile açar; **Indicators** ve **Tray** salt
  okunur durum sayfalarıdır (`~/.local/state/omarchy/indicators` altındaki durum
  dosyaları, oturum veri yolundaki StatusNotifier öğeleri); **Shure MV7+**
  mikrofon bağlıyken `omarchy-audio-mv7plus --json` gösterir. Daha fazla kontrol:
  güç profili çipleri (`omarchy-powerprofiles-set`), monitör döndürme
  (`omarchy-hyprland-monitor-rotate`), Bluetooth tarama/eşleştirme/unutma
  (`omarchy-bluetooth`), Hava durumu °C/°F (`unit`, Omarchy shell'in kendi ayar
  mutator'ı üzerinden `omarchy-shell shell setBarWidget` ile yazılır, böylece
  shell.json'a eşzamanlı bir shell düzenlemesi asla ezilmez) ve konum
  (`omarchy-weather-location --set/--clear`), giriş cihazları (`pactl
  set-default-source`) ve Sistem'de en çok CPU kullanan süreçler. Hava durumu
  sayfası tahminleri yalnız yerel isteğe bağlı `omarchy-remote weather on`
  (varsayılan kapalı) sonrasında ve yalnız Hava durumu widget'ı bardayken bu
  bilgisayar üzerinden alır; yanıt bayt sınırı ve tüm istek boyunca uygulanan
  toplam son tarihle okunur (zamanlayıcı, takılan bir okumayı bütçede kesmek için
  soketi kapatır). Simge yanıtları tek bir tanımlayıcıdan 512 KiB sınırıyla okunur
  ve gerçek görüntü verisi olmalıdır (PNG/SVG/XPM), yalnız simge dizinleri içinde
  çözülür. Wi-Fi profili etkinleştirme `nmcli`'nin çıkış durumunu denetler ve
  bağlantının etkin olduğunu doğrular. FPS kurulumu `autostart.lua` dosyasını
  özel geçici dosyalarla atomik olarak düzenler ve sembolik bağlı dosyayı hedefine
  izler, böylece dotfile ile yönetilen yapılandırma bağlı kalır.
- **OBS Studio kontrolü**: kumanda sayfası başlığındaki OBS simgesi, OBS'nin
  kendi `obs-websocket` v5 sunucusu (`127.0.0.1:4455`, yalnız yerel arayüz;
  parola OBS'nin `obs-websocket/config.json` dosyasından okunur, eklenti
  ayarlarındaki `obs` ile isteğe bağlı geçersiz kılınabilir) üzerinden çalışan
  yerel **OBS Studio** sayfasını açar. OBS kontrolü **isteğe bağlıdır**:
  bilgisayarda `omarchy-remote obs on` çalıştırın (OBS yapılandırmasında
  WebSocket sunucusunu açar, parola yoksa üretir — OBS'yi yeniden başlatın) ve
  telefona `omarchy-remote perms <telefon> allow obs_control` iznini verin
  (varsayılan kapalı). Sayfa yayın ve kayıt rozetlerini geçen süreyle (ve
  duraklatma durumuyla), yayını ve kaydı başlatmayı/durdurmayı (durdurma
  telefonda onay ister, bilgisayar onaysız durdurmayı reddeder), kaydı
  duraklatmayı, sanal kamerayı, tekrar tamponunu kaydetmeyi/başlatmayı, program
  ve önizleme sahneleriyle stüdyo modunu ve geçiş tetiklemeyi, sahne
  değiştirmeyi (stüdyo modunda uzun basma önizleme seçer), geçerli program
  sahnesindeki kaynakların görünürlüğünü, ekran yakalamanın imleç düğmesini ve
  bir **seçici** düğmesini gösterir. `omarchy-remote obs on`,
  xdg-desktop-portal-hyprland'ın kaynak seçicisini (bu eklenti dizinindeki)
  `omarchy-obs-picker` programına yönlendirir: seçici telefona sorar, böylece
  OBS sayfasında bilgisayarın ekranları, açık pencereleri ve çalışma alanlarıyla
  yerel bir **Yakalanacak kaynağı seç** paneli açılır; seçilen ekran veya pencere
  hemen yakalama kaynağı olur, **Region on computer** ise o isteği bilgisayarın
  GTK seçicisine devreder. Telefon paneli yalnız OBS sayfası açıkken belirir ve
  yanıt gelmezse bilgisayardaki seçiciye düşer. Kaynak seçmek OBS'yi yeniden
  başlatır (yayın veya kayıt sırasında reddedilir), böylece eski portal oturumu
  seçiciyi engellemez ve kayıtlı geri yükleme anahtarı silinir; OBS yeniden
  sorar. Ses girişlerinin susturma ve ses düzeyini, sahne geçişini ve süresini, OBS FPS/CPU/atlanan kare
  istatistiklerini gösterir. Oyun çalışırken ikinci ekran, süreyle birlikte bir
  **LIVE/REC** etiketi gösterir ve bu etiket aynı sayfayı açar. OBS çalışmıyor,
  WebSocket sunucusu kapalı veya telefonda `obs_control` yoksa sayfa ne
  yapılacağını söyler. `omarchy-remote obs status` canlı durumu terminalden
  yazdırır.
- **Kilitle ve sunum**: telefonun **present** düğmesi (eylem satırındaki ekran
  simgesi) bir sayfa açar: **Lock computer** (bu oturumu Omarchy'nin yaptığı gibi
  kilitler: `omarchy-system-lock`, yedek `loginctl lock-session` / `hyprlock`),
  **presentation mode**, **previous / next slide** (`wtype` ile odaklı pencereye
  sağ/sol tuşlar), **black screen** ve bir **laser pointer**. Sunum modunda shell
  bilgisayarda siyah bir katman veya fareyi izleyen kırmızı bir nokta çizer
  (`PresentOverlay.qml`, overlay katmanı, girdi-geçirgen); telefon yalnız
  `POST /api/present` ile açar/kapatır.
- **Telefonda masaüstü bildirimleri ve aramalar**: bu bilgisayarda gösterilen
  bildirimler (shell'in bildirim geçmişi: görünürken `live.json`, sonrasında
  `history.json`, Rahatsız Etmeyin ve zil susturmasına saygılı) eşleşmiş
  telefonlara iletilir ve kumanda sayfasında **COMPUTER** altında listelenir, her
  kart kapatılabilir. Servisin kendi bildirimleri geri yansıtılmaz. Telefonda
  gelen bir arama, telefonun kendi **Answer / Decline** düğmeleriyle bir arama
  kartı olarak iletilir (arama bildiriminin eylemlerinden alınır), böylece bir
  arama bilgisayarın barından yanıtlanabilir veya reddedilebilir; diğer telefon
  bildirimleri yalnız mesaj filtresini korur.
- **Anında oyun klipleri ve FPS geçmişi**: tam ekran oyun çalışırken ve
  `gpu-screen-recorder` kuruluysa servis 30 saniyelik bir tekrar tamponu (RAM)
  tutar ve ikinci ekran bunu `~/Videos/Game Clips/` içine kaydeden bir **klip**
  düğmesi gösterir (`POST /api/game/clip`). FPS kartı ayrıca `GET /api/game`'in
  döndürdüğü örneklerden (`history`) ~90 saniyelik dönen bir FPS grafiği çizer.
  Klip oyunla başlar ve oyun bitince durur.
- **Telefondan ekran görüntüleri**: telefonun ekran görüntüsü düğmesi (kumanda
  sayfasında ve oyun ikinci ekranında) `POST /api/screenshot` çağırır: servis bu
  bilgisayarın ekranını `grim` ile yakalar (tüm masaüstü, yedek olarak
  `gpu-screen-recorder`'ın monitör ekran görüntüsü), `~/Pictures/Screenshots/
  Screenshot_YYYY-MM-DD_HH-MM-SS.png` olarak kaydeder (`$XDG_PICTURES_DIR`
  dikkate alınır; klasör 0700, PNG 0600, yalnız sahibi — tüm masaüstünün resmi
  olduğu için) ve aynı PNG'yi isteyen telefon için kuyruğa alır, böylece olağan
  "File received" bildirimiyle `Downloads/OmarchyRemote/` içine ulaşır. Telefon
  bildirim çubuğunda "Screenshot saved: …" gösterir (oyun ikinci ekranı alt
  kısımda gösterir).
- **Devam ettirilebilir aktarımlar**: bir telefon için kuyruğa alınan dosya
  `Downloads/OmarchyRemote/` içinde gizli bir bekleyen girişe indirilir ve bağlantı
  kopunca ulaştığı bayttan devam eder (`/api/outbox` üzerinde `Range:
  bytes=<offset>-`), dosya hâlâ kuyruktayken artan gecikmeyle yeniden dener;
  telefon kaydedilen yüzdeyi gösteren bir "duraklatıldı — yeniden deneniyor"
  bildirimi gösterir ve dosyayı yalnız tamamlanınca açığa çıkarır. **Phone Files**
  penceresinde Pause / Resume düğmesi geçerli kopyayı duraklatır (indirmeler
  `Range` ile devam eder, yüklemeler dosyalar arasında duraklar ve başarısız bir
  dosyayı yeniden dener) ve telefon bunun için `/p2p/fs/get` üzerinde `Range`
  sunar. İndirmeler sınırlıdır: bir `.part` dosyasına yazılan baytlar telefonun
  listesinin vaat ettiği boyutu (yeniden başlamalar genelinde kümülatif) veya bu
  bilgisayardaki boş alanın 512 MiB rezervi aşan kısmını asla geçemez; listelediğinden
  fazlasını gönderen bir telefon veya diski dolduracak bir aktarım iptal edilir ve
  yarım dosya silinir.
- **Telefon seçme**: tek telefonla *Send to phone*, yapıştır simgesi ve ayna
  simgesi hemen işlem yapar. Birkaç telefonda Nautilus bir cihaz alt menüsü
  gösterir, yapıştır simgesi panelin altında kısa bir liste açar ve ayna simgesi
  hangi telefonun yansıtılacağını sorar — bir oturum ömrü boyunca tek bir telefona
  aittir, böylece ikinci bir telefon başka telefonun yayınına katılamaz veya onu
  izleyemez.
- **Eşleştirme**: QR kodu tek kullanımlık bir eşleştirme anahtarı taşır (asla API
  token'ı değil) ve her telefon bunu kendi token'ıyla değişir. Anahtar her
  başlangıçta yeniden üretilir, böylece yeni bir telefonu yalnız taze bir QR kayıt
  edebilir — zaten eşleşmiş telefon yeniden başlamalarda çalışmaya devam eder.
  Telefon servis sertifikasını SHA-256 ile pinler.

## Gereksinimler

- Wayland'de Omarchy (`/usr/share/omarchy` ve `WAYLAND_DISPLAY` gerekir; servis
  aksi hâlde başlamayı reddeder)
- `python-gobject` ile `python3` (Omarchy'de zaten var)
- `openssl`, `qrencode`, `wl-clipboard`, PipeWire (`wpctl`)
- Bağlı telefon klasörleri için `fuse3` (`fusermount3`, `libfuse3`)
- **Ayna** için `ffmpeg`. Telefonun H.265 (HEVC) yayınını çözer ve ffmpeg'in
  yapabildiği yerde GPU'yu kullanır: `cuda` (NVIDIA), `vaapi` (AMD/Intel) veya
  ikisi de yoksa CPU. `ffmpeg -hwaccels` ile denetleyin.
- İsteğe bağlı: **Send to phone** için `nautilus-python`
- Android 16 (API 36) çalıştıran telefonda Android uygulaması
- İki cihaz aynı ağda

## Kurulum

```bash
omarchy plugin add https://github.com/nixoslinuxb/omarchy-remote-plugin.git --yes
omarchy plugin enable yhcramo.remote --section right
```

1. Yeni bar simgesine tıklayın, ardından **Start** (oynat simgesi). Bir QR kodu
   görünür.
2. Eşlik eden uygulamayı kurun ve o QR kodunu tarayın. Telefon bağlanınca panel
   kod yerine durum gösterir; küçük QR düğmesi başka bir cihaz eşleştirirken onu
   geri getirir.
3. LAN'ınız için **8765/tcp** portunu açın, yoksa telefon eşleşir ama her istek
   başarısız olur. `ufw` ile, alt ağı kendi ağınızla değiştirerek:

   ```bash
   sudo ufw allow from 192.168.1.0/24 to any port 8765 proto tcp
   ```

Eklenti dizini servisin kendisini içerir, bu yüzden `~/.local/bin` içine hiçbir
şey kopyalanmaz.

### İsteğe bağlı: Send to phone

**Folio** (Omarchy'nin dosya yöneticisi):

```bash
./folio-install.sh
```

`~/.local/share/folio/plugins/omarchy-remote/` altına eşleşmiş telefonları öğe
olarak listeleyen bir Folio eklentisi kurar. Dosyaları seçin, ardından **Share →
Send to Phone → <telefon>**; telefon onları bir sonraki yoklamasında indirir.
Birkaç telefon varsa alt menü seçimdir, böylece bakmadığınız bir telefona hiçbir
şey gönderilmez. Folio'da F5 ile eklentileri yeniden yükleyin.

**Nautilus**, onun yerine kullanıyorsanız:

```bash
./install.sh
nautilus -q
```

`install.sh`, `nautilus/send-to-phone.py` dosyasını
`~/.local/share/nautilus-python/extensions/` içine kopyalar. Bir veya daha fazla
dosyaya sağ tıklayın ve **Send to phone** seçin; birkaç telefonda o da bir alt
menüdür.

**Komut satırı**, geri kalan her şey için (bir betik, başlatıcı, tuş ataması):

```bash
omarchy-remote send --device M2101K6G file.pdf   # ad veya cihaz kimliğiyle
omarchy-remote send file.pdf                     # hangi telefonu sorar
```

`--device` olmadan ve birden fazla telefon eşleşmişse Omarchy'nin menüsünü açar,
oradan seçersiniz.

## Durdurma, yeniden başlatma ve kaldırma

- **Durdur / başlat**: açılır penceredeki iki simge düğmesi. Durdurmak işaretçi
  daemon'unu da durdurur ve kuyruktaki kartları temizler.
- **Kaldırma**:

  ```bash
  omarchy plugin remove yhcramo.remote
  rm -rf ~/.local/state/omarchy-remote        # giden kutusu ve ayna adresi
  rm -f ~/.local/share/nautilus-python/extensions/send-to-phone.py
  rm -rf ~/.local/share/folio/plugins/omarchy-remote
  sudo ufw delete allow from 192.168.1.0/24 to any port 8765 proto tcp
  ```

  Oyun FPS kurulumu elle de kaldırılabilir: `~/.config/hypr/autostart.lua`
  dosyasındaki işaretli `-- >>> omarchy-remote fps` bloğunu silin,
  `~/.config/environment.d/90-omarchy-remote-fps.conf` dosyasını kaldırın,
  `systemctl --user unset-environment RUSTHUD` çalıştırın (ve `systemctl --user
  daemon-reload`), rusthud dosyalarını artık istemiyorsanız kaldırın
  (`~/.local/share/rusthud`, `~/.local/share/vulkan/implicit_layer.d/rusthud.*.json`,
  `~/.local/bin/rusthud`). Eklenti önceki bir sürümün kurduğu gizli MangoHud
  sarmalayıcısını, katman manifestini ve `~/.local/state/omarchy-remote/mangohud`
  günlüklerini de kaldırır; sistem MangoHud paketini asla kaldırmaz.

  Eklenti shell veya Omarchy yapılandırmanızı asla düzenlemez. Yukarıdaki işaretli
  env bloğu ve env dosyası dışında oluşturduğu dosyalar `$XDG_RUNTIME_DIR` altındaki
  çalışma zamanı dizini (tmpfs, oturum kapanınca silinir), `$XDG_STATE_HOME`
  altındaki durum dizini (giden kutusu, ayna adresi, TLS kimliği), `~/Phones`
  altındaki FUSE bağlantı dizini ve `~/Documents/omarchy-remote/` içine yüklenen
  dosyalardır.

## Güvenlik ve izinler

- Servis **yalnız LAN adresine** bağlanır, her arayüze değil, ve bir kez üretilip
  durum dizininde saklanan (SSH host anahtarı gibi) kendinden imzalı sertifikayla
  HTTPS sunar. Eşleşmiş telefonlar SHA-256 parmak izini pinler, böylece servis
  yeniden başlamaları ve yeniden önyüklemeler eşleşmeyi korur; yeni telefon kaydeden
  eşleştirme anahtarı yine her başlangıçta döner.
- Eşleştirme QR kodunun içindeki tek kullanımlık bir anahtar kullanır, her
  başlangıçta yeniden üretilir, böylece yeni telefona yalnız taze QR kayıt yapar.
  Anahtar **cihaz başına token** ile değişilir; o token yeniden başlamaları atlatır,
  telefonlar eşleşmiş kalır.
- Tüm API çağrıları token'ı `X-Token` başlığında ister. Token sorgu dizesinden asla
  kabul edilmez, böylece günlüklere sızamaz. Bir telefonun verisini okuyan veya
  yazan her uç nokta o token'ın cihazına kapsamlıdır; barın kendi istemcisi ayrı
  bir yerel cihazdır ve bir telefon tarafından eşleşmeden çıkarılamaz.
- Yansıtılan bir ekran açıldığı telefona aittir: video ve ses yüklemeleri başka
  hiçbir cihazdan kabul edilmez ve yayını yalnız bu bilgisayardaki izleyici okuyabilir
  veya girdi enjekte edebilir.
- Telefon QR kodundan gelen sertifika parmak izini pinler; yanlış pin TLS el
  sıkışmasında başarısız olur.
- **Aynalarken pano**: ayna açıkken telefonun erişilebilirlik servisi pano
  değişikliklerini ayna penceresiyle paylaşır ve pencere bilgisayar pano
  değişikliklerini telefona gönderir. Hassas işaretli klipler (parolalar, OTP'ler)
  yansıtılmaz. Pano eşitlemesini tamamen kapatmak için `OMARCHY_MIRROR_CLIPBOARD=0`.
- **Bildirim erişimi** bu eklentiye değil, telefondaki eşlik eden uygulamaya
  verilir. Yalnız mesaj benzeri bildirimler (veya SMS uygulamasının kendi kartları)
  iletilir; OTP'ler, banka uyarıları ve diğer uygulama bildirimleri iletilmez.
- **Reply / Mark read** bildirimin kendi remote-input ve okundu-işaretle
  eylemlerini kullanır. Servis, bildirimin ilan etmediği bir eylemi reddeder.
- İşaretçi daemon'u `/dev/uinput` dosyasına yazar; gerçek tıklama ve sürüklemeleri
  bu mümkün kılar. Servisle birlikte durdurulur.
- **Telefon başına izinler**: komut çalıştırabilen veya sistemi değiştirebilen
  eylemler `devices.json` içinde telefon başına saklanan ayrı yeteneklerdir. Her
  telefon için **varsayılan kapalıdır** ve bilgisayarda `omarchy-remote perms
  <telefon> allow <izin>` ile verilir (`deny` geri alır; `omarchy-remote perms`
  her telefonu ve yeteneği listeler):
  - `terminal` — telefonun terminal sayfası bu bilgisayarda bir terminal açıp
    yazdığınız komutu çalıştırabilir (`POST /api/terminal`);
  - `system_update` — Updates sayfası bu bilgisayarda `omarchy-update`
    başlatabilir;
  - `bluetooth_forget` — Bluetooth sayfası bu bilgisayardan eşleşmiş bir cihazı
    kaldırabilir (bağlan/kes ve tarama kullanılabilir kalır);
  - `apps_launch` — Apps sayfası bu bilgisayarın başlatıcısından bir uygulama
    açabilir (varsayılan açık, reddedilebilir);
  - `obs_control` — OBS sayfası obs-websocket üzerinden OBS Studio'yu
    yönetebilir (sahne değiştir, kaynakları aç/kapat, sustur/ses değiştir, yayın
    ve kaydı başlat/durdur; varsayılan kapalı).
  Telefon kendi yeteneklerini `/api/state` içinde görür; reddedilen bir eylem HTTP
  403 `permission required: <ad>` döner ve telefon yapmak yerine bir bildirim
  gösterir. İzinleri yalnız bilgisayarın kendi bar istemcisi değiştirebilir
  (`POST /api/device/permissions`), böylece eşleşmiş bir telefon kendi izinlerini
  genişletemez.
- **Telefonda onay**: eşleşmeyi kaldırma, sistem güncellemesi başlatma, bir
  Bluetooth cihazını unutma ve OBS yayınını veya kaydını durdurma işlemleri,
  bilgisayarda bir şey olmadan önce telefonda "emin misiniz?" diye sorar.
- **Tehdit modeli, kısaca**: bu eklenti eşleşmiş bir telefona kontrol için
  (işaretçi, klavye, medya, pano, bildirimler, dosyalar, aynalama, sunum) klavye
  başındaki biriyle aynı güveni ve yukarıdaki eylemler için açık, geri alınabilir
  bir yetenek verir. Eşleştirme anahtarı yalnız QR kodunda yaşar ve her başlangıçta
  döner; her telefon kendi token'ını tutar; sertifika pinlenir, böylece LAN'daki
  başka bir makine bilgisayar gibi görünemez (ve değişen sertifika sessizce yeniden
  güvenmek yerine "QR'ı yeniden tarayın" gösterir). Token'ını kaybeden veya
  eşleşmeden çıkarılan telefon anında çalışmayı durdurur ve P2P izinleri, giden
  kutusu, pano kuyruğu ve bildirimleri düşürülür. Çalınan eşleşmiş bir telefon
  onu bardan eşleşmeden çıkarana kadar yeteneklerinin izin verdiği her şeyi hâlâ
  yapabilir — artık sahip olmadığınız telefonları eşleşmeden çıkarın.

## Geliştirme testleri

Servis yardımcılarının `tests/` altında birim testleri vardır (standart kütüphane
`unittest` ve servisin içe aktardığı PyGObject), dahası gerçek istek işleyicisini
yerel bir portta süren süreç-içi bir HTTP entegrasyon paketi: kimlik doğrulama,
403 izin kapıları ve anında geri alma, eşleştirme anahtarı değişimi ve deneme hız
sınırı, bozuk JSON, aşırı büyük gövdeler ve kapatılmış kimlik doğrulanmamış
bağlantılar. Sistem Python'uyla çalıştırın:

```bash
python3 -m unittest discover -s tests -v
```

GitHub Actions aynı testleri çalıştırır (`.github/workflows/ci.yml`).

Eklentiler Omarchy shell'inde sanal alan olmadan çalışır. Bu dahil herhangi bir
üçüncü taraf eklentisini etkinleştirmeden önce kodu okuyun.

## Nasıl çalışır

| Parça | Rol |
|---|---|
| `BarWidget.qml` | Bar simgesi, açılır pencere, QR, başlat/durdur, pano/sustur/ayna eylemleri |
| `NotifyOverlay.qml` | Mesaj kartları ve satır içi yanıt kutusu |
| `omarchy-remote` | HTTPS servisi, MPRIS/PipeWire köprüsü, yüklemeler, giden kutusu |
| `omarchy-remote-pointer` | `/dev/uinput` düğmeleri ve Hyprland imleç sarımı |
| `omarchy-mirror` | Ayna penceresini açar, kapatır veya inceler |
| `omarchy-mirror-view` | Ayna penceresi: telefon yayınını çözer, girdiyi geri gönderir |
| `nautilus/send-to-phone.py` | Giden kutusunu dolduran Nautilus sağ tık öğesi |

Çalışma zamanı durumu `$XDG_RUNTIME_DIR/omarchy-remote/` altında yaşar
(`state.json`, `token`, `cert.pem`, `service.log`, bildirim dosyaları). Günlük
2 MB'ta döner.

## Lisans

MIT — [LICENSE](LICENSE) dosyasına bakın.
