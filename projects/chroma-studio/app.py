"""Desktop front end. Run START_WINDOWS.cmd on Windows."""
import os
# Wide BLAS thread pools slow down the many small neural edge evaluations.
os.environ['OPENBLAS_NUM_THREADS'] = '1'
os.environ['OMP_NUM_THREADS'] = '1'

from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from queue import Empty, Queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import colorchooser, filedialog, font, messagebox, ttk

import numpy as np
from PIL import Image, ImageTk

from matting import Settings, matte, select_key
from media import (PHOTOS, FILMS, PHOTO_FORMATS, VIDEO_FORMATS, Cancelled,
                   export, flatten, image_at, inspect_file, output_format)

PAPER = '#f3f4ee'
INK = '#162d28'
MUTED = '#526761'
ACCENT = '#17644f'
MINT = '#dcf3a5'
STAGE = '#192827'
WHITE = '#ffffff'
LABELS = {'auto':'Авто · с прозрачностью', 'png':'PNG · прозрачный', 'webp':'WebP · прозрачный',
          'tiff':'TIFF · прозрачный', 'jpg':'JPEG · цветной фон', 'mov':'MOV · ProRes 4444',
          'webm':'WebM · VP9 с альфа-каналом', 'mkv':'MKV · FFV1 с альфа-каналом',
          'mp4':'MP4 · H.264, цветной фон'}


def clock(sec):
    return f'{int(sec)//60:02d}:{sec%60:05.2f}'


@lru_cache(maxsize=4)
def checker(w, h):
    y, x = np.ogrid[:h, :w]
    a = np.where(((x//13 + y//13) % 2)[...,None], [140,152,148], [184,193,188])
    return Image.fromarray(np.uint8(a))


class Studio:
    def __init__(self, root):
        self.root = root
        self.src = self.original = self.cut = self.default_key = self.manual = None
        self.folder = self.last = self.pending = None
        self.after_edit = self.after_seek = self.after_draw = None
        self.rev = 0
        self.busy = self.closing = self.picking = self.zoom = False
        self.pan = (.5,.5)
        self.drag = self.mapping = None
        self.events = Queue()
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='preview')
        self.cancel_event = threading.Event()
        self.values = [tk.DoubleVar(value=v) for v in (50,50,80)]
        self.protect = tk.BooleanVar()
        self.mode = tk.StringVar(value='Результат')
        self.backdrop = tk.StringVar(value='Шахматка')
        self.format = tk.StringVar(value=LABELS['auto'])
        self.fill = '#ffffff'
        self.filename = tk.StringVar(value='Предпросмотр')
        self.info = tk.StringVar(value='')
        self.status = tk.StringVar(value='Выберите фото или видео.')
        self.time_text = tk.StringVar(value='')
        self.out_text = tk.StringVar(value='Рядом с исходником')
        self.key_text = tk.StringVar(value='Авто')
        self.build()
        self.root.protocol('WM_DELETE_WINDOW', self.close)
        self.root.after(75, self.poll)
        self.root.bind('<Control-o>', lambda e: self.choose())
        self.root.bind('<Escape>', lambda e: self.escape())

    def build(self):
        r = self.root
        r.title('Chroma Studio — удаление зелёного фона')
        width = min(1180, r.winfo_screenwidth()-48)
        height = min(765, r.winfo_screenheight()-80)
        r.geometry(f'{max(800,width)}x{max(570,height)}')
        r.minsize(800,570)
        r.configure(bg=PAPER)
        families = {name.casefold(): name for name in font.families()}
        preferred = ('Inter', 'Instrument Sans', 'Segoe UI', 'DejaVu Sans')
        self.face = next((families[name.casefold()] for name in preferred if name.casefold() in families),
                         font.nametofont('TkDefaultFont').actual('family'))
        style = ttk.Style()
        style.theme_use('clam')
        style.configure('.', font=(self.face,-13), background=PAPER, foreground=INK)
        style.configure('TButton', padding=(10,6), background='#e3e9df', borderwidth=0)
        style.map('TButton',background=[('pressed','#c4d3c9'),('active','#d3dfd3')])
        style.configure('TCombobox', fieldbackground=WHITE, padding=4)
        style.configure('TCheckbutton', background=PAPER, font=(self.face,-12))
        style.configure('Horizontal.TScale', troughcolor='#d6dfd2', background=ACCENT, sliderlength=17)
        style.configure('Horizontal.TProgressbar',troughcolor='#e0e6da',background=ACCENT)
        banner=tk.Frame(r,bg=INK)
        banner.pack(fill='x')
        self.label(banner,'Chroma Studio',24,'bold',INK,WHITE).pack(side='left',padx=22,pady=12)
        self.open_button=tk.Button(banner,text='Открыть файл…',command=self.choose,bg=MINT,fg=INK,
                                   activebackground='#c4e58b',relief='flat',bd=0,padx=16,pady=7,
                                   font=(self.face,-13,'bold'),cursor='hand2')
        self.open_button.pack(side='right',padx=20)
        body=tk.Frame(r,bg=PAPER); body.pack(expand=True,fill='both',padx=16,pady=(12,6))
        body.columnconfigure(0,weight=1); body.rowconfigure(0,weight=1)
        left=tk.Frame(body,bg=STAGE); left.grid(row=0,column=0,sticky='nsew',padx=(0,12))
        left.columnconfigure(0, weight=1); left.rowconfigure(1, weight=1)
        bar=tk.Frame(left,bg=STAGE); bar.grid(row=0,column=0,sticky='ew')
        self.label(bar,self.filename,15,'bold',STAGE,WHITE).pack(side='left',padx=12,pady=10)
        self.label(bar,self.info,11,'normal',STAGE,'#b3c4bc').pack(side='right',padx=12)
        self.canvas=tk.Canvas(left,bg=STAGE,highlightthickness=0)
        self.canvas.grid(row=1,column=0,sticky='nsew')
        self.canvas.bind('<Configure>',lambda e:self.schedule_draw())
        self.canvas.bind('<Button-1>',self.press)
        self.canvas.bind('<B1-Motion>',self.move)
        self.canvas.bind('<ButtonRelease-1>',lambda e:setattr(self,'drag',None))
        try:
            from tkinterdnd2 import DND_FILES
            self.canvas.drop_target_register(DND_FILES)
            self.canvas.dnd_bind('<<Drop>>',self.drop)
        except (ImportError, AttributeError, tk.TclError):
            pass
        views=tk.Frame(left,bg=STAGE); views.grid(row=2,column=0,sticky='ew',padx=8,pady=7)
        for label in ['Результат','Исходник','Маска']:
            tk.Radiobutton(views,text=label,variable=self.mode,value=label,indicatoron=0,
                selectcolor='#38584d',fg=WHITE,bg='#233b35',activeforeground=WHITE,activebackground='#426357',
                bd=0,highlightthickness=0,padx=7,pady=5,font=(self.face,-12),command=self.draw).pack(side='left',padx=1)
        self.zoom_btn=tk.Button(views,text='1:1',command=self.toggle_zoom,fg=WHITE,bg='#233b35',
                                relief='flat',bd=0,padx=7,pady=5,font=(self.face,-12))
        self.zoom_btn.pack(side='right')
        bg_menu=ttk.Combobox(views,textvariable=self.backdrop,values=['Шахматка','Светлый','Тёмный'],
                             state='readonly',width=10,font=(self.face,-11))
        bg_menu.pack(side='right',padx=5); bg_menu.bind('<<ComboboxSelected>>',lambda e:self.draw())
        self.timeline=tk.Frame(left,bg=STAGE)
        self.seekbar=ttk.Scale(self.timeline,from_=0,to=1,command=self.seek_changed)
        self.seekbar.pack(side='left',expand=True,fill='x',padx=(10,6))
        self.label(self.timeline,self.time_text,11,'normal',STAGE,WHITE).pack(side='right',padx=10)
        # Scroll shorter screens without hiding the export action.
        panel=tk.Frame(body,bg=PAPER,width=315); panel.grid(row=0,column=1,sticky='ns')
        panel.grid_propagate(False); panel.rowconfigure(0,weight=1); panel.columnconfigure(0,weight=1)
        pc=tk.Canvas(panel,bg=PAPER,highlightthickness=0,width=302)
        pc.grid(row=0,column=0,sticky='nsew')
        scroll=ttk.Scrollbar(panel,orient='vertical',command=pc.yview)
        scroll.grid(row=0,column=1,sticky='ns')
        pc.configure(yscrollcommand=scroll.set)
        settings=tk.Frame(pc,bg=PAPER)
        item=pc.create_window(0,0,anchor='nw',window=settings)
        settings.bind('<Configure>',lambda e:pc.configure(scrollregion=pc.bbox('all')))
        pc.bind('<Configure>',lambda e:pc.itemconfig(item,width=e.width))
        def wheel(event):
            hot=r.winfo_containing(event.x_root,event.y_root)
            if hot and str(hot).startswith(str(panel)):
                pc.yview_scroll(-1 if event.delta>0 else 1,'units')
        r.bind_all('<MouseWheel>',wheel,add='+')
        self.label(settings,'Цвет экрана',19,'bold').pack(anchor='w')
        keyrow=tk.Frame(settings,bg=PAPER); keyrow.pack(fill='x',pady=(6,10))
        self.swatch=tk.Label(keyrow,text='  ',bg='#639749',width=2); self.swatch.pack(side='left',padx=(0,5))
        self.label(keyrow,self.key_text,11).pack(side='left')
        ttk.Button(keyrow,text='Пипетка',command=self.pick).pack(side='right')
        ttk.Button(keyrow,text='Авто',command=self.auto_key).pack(side='right',padx=3)
        self.label(settings,'Маска и края',19,'bold').pack(anchor='w',pady=(3,1))
        for title,var in zip(('Сила удаления','Мягкость края','Убрать зелёный ореол'),self.values):
            row=tk.Frame(settings,bg=PAPER); row.pack(fill='x',pady=(5,0))
            self.label(row,title,13).pack(side='left')
            pct=self.label(row,'',12,'bold'); pct.pack(side='right',padx=5)
            def setting(*_,v=var,l=pct):
                l.configure(text=f'{v.get():.0f}%')
                self.schedule_edit()
            var.trace_add('write', setting); pct.configure(text=f'{var.get():.0f}%')
            ttk.Scale(settings,from_=0,to=100,variable=var).pack(fill='x',pady=(2,3),padx=(0,2))
        ttk.Checkbutton(settings,text='Сохранить замкнутую зелень',variable=self.protect,
                        command=self.schedule_edit).pack(anchor='w',pady=(4,6))
        ttk.Separator(settings).pack(fill='x',pady=(4,6))
        self.label(settings,'Экспорт',19,'bold').pack(anchor='w')
        self.fmtbox=ttk.Combobox(settings,textvariable=self.format,values=[LABELS['auto']],state='readonly')
        self.fmtbox.pack(fill='x',pady=(6,3)); self.fmtbox.bind('<<ComboboxSelected>>',lambda e:self.format_changed())
        self.fill_btn=ttk.Button(settings,text='Цвет подложки…',command=self.choose_fill)
        self.dest_btn=ttk.Button(settings,text='Папка результата…',command=self.choose_folder)
        self.dest_btn.pack(fill='x',pady=(4,1)); self.label(settings,self.out_text,11,color=MUTED).pack(anchor='w')
        self.export_btn=tk.Button(panel,text='Сохранить файл',command=self.run_export,fg=WHITE,bg=ACCENT,
                                  activebackground='#20503f',activeforeground=WHITE,relief='flat',
                                  bd=0,pady=10,font=(self.face,-15,'bold'),state='disabled')
        self.export_btn.grid(row=1,column=0,columnspan=2,sticky='ew',pady=(8,0))
        bottom=tk.Frame(r,bg=PAPER); bottom.pack(fill='x',padx=17,pady=(0,9))
        self.progress=ttk.Progressbar(bottom,length=95,maximum=100)
        self.progress.pack(side='left',padx=(0,10))
        self.action=ttk.Button(bottom,text='Инструкция',command=self.show_manual)
        self.action.pack(side='right')
        self.label(bottom,self.status,12,color=MUTED).pack(side='left',fill='x',expand=True)

    def label(self, parent, value, size, weight='normal', bg=PAPER, color=INK):
        opt={'textvariable':value} if isinstance(value,tk.Variable) else {'text':value}
        return tk.Label(parent,**opt,font=(self.face,-size,weight),bg=bg,fg=color,anchor='w')

    def show_manual(self):
        open_path(Path(__file__).with_name('INSTRUCTION.html'))

    def choose(self):
        if self.busy: return
        exts=' '.join('*'+e for e in sorted(PHOTOS|FILMS))
        path=filedialog.askopenfilename(title='Фото или видео',filetypes=[('Фото и видео',exts),('Все файлы','*')])
        if path: self.open_file(path)

    def drop(self,event):
        paths=self.root.tk.splitlist(event.data)
        if paths and not self.busy: self.open_file(paths[0])

    def submit(self, kind, fn):
        self.rev+=1
        version=self.rev
        if self.pending: self.pending.cancel()
        def work():
            try: self.events.put((kind,version,fn()))
            except Exception as e: self.events.put(('error',version,str(e)))
        self.pending=self.pool.submit(work)

    def open_file(self,path):
        if self.busy: return
        for attr in ('after_edit','after_seek'):
            job=getattr(self,attr)
            if job: self.root.after_cancel(job); setattr(self,attr,None)
        self.src=self.original=self.cut=self.default_key=self.manual=self.last=None
        self.picking=False; self.zoom=False; self.pan=(.5,.5)
        self.zoom_btn.configure(text='1:1'); self.canvas.configure(cursor='')
        self.mode.set('Результат'); self.filename.set(Path(path).name[:60]); self.info.set('')
        self.timeline.grid_remove(); self.export_btn.config(state='disabled')
        self.progress['value']=0; self.status.set('Открываю файл…')
        self.action.configure(text='Инструкция',command=self.show_manual)
        self.draw()
        def load():
            src=inspect_file(path)
            orig=image_at(src)
            return src,orig,select_key(orig)
        self.submit('load',load)

    def cfg(self):
        return Settings(*(v.get()/100 for v in self.values),enclosed=self.protect.get(),key=self.manual)

    def refresh(self):
        self.after_edit=None
        if self.original is None: return
        im, cfg, key = self.original,self.cfg(),self.default_key
        self.submit('matte',lambda:matte(im,cfg,key))

    def schedule_edit(self):
        if self.after_edit: self.root.after_cancel(self.after_edit)
        self.after_edit=self.root.after(180,self.refresh)

    def seek_changed(self, value):
        if not self.src or self.src.kind=='photo': return
        self.time_text.set(clock(float(value))+' / '+clock(self.src.duration))
        if self.after_seek: self.root.after_cancel(self.after_seek)
        self.after_seek=self.root.after(210,self.do_seek)

    def do_seek(self):
        self.after_seek=None
        if not self.src or self.src.kind=='photo': return
        src,sec=self.src,self.seekbar.get()
        if self.after_edit: self.root.after_cancel(self.after_edit); self.after_edit=None
        self.original=self.cut=None
        self.submit('frame',lambda:image_at(src,sec))

    def update_key(self):
        key=self.manual or self.default_key
        self.key_text.set('Пипетка' if self.manual else 'Авто')
        self.swatch.configure(bg='#%02x%02x%02x'%key if key else '#8c9990')

    def auto_key(self):
        self.manual=None; self.picking=False; self.canvas.configure(cursor='')
        self.mode.set('Результат'); self.update_key(); self.schedule_edit()

    def pick(self):
        if self.original is None: return
        self.picking=True; self.mode.set('Исходник'); self.canvas.configure(cursor='crosshair')
        self.status.set('Щёлкните по зелёному фону в исходном кадре.')
        self.draw()

    def press(self,e):
        if self.original is None or not self.mapping: return
        left,top,scale,x0,y0,w,h=self.mapping
        if not(left<=e.x<left+w and top<=e.y<top+h): return
        if self.picking:
            x=int(x0+(e.x-left)/scale); y=int(y0+(e.y-top)/scale)
            box=(max(0,x-2),max(0,y-2),min(self.original.width,x+3),min(self.original.height,y+3))
            px=np.asarray(self.original.crop(box))
            samples=px[px[...,3]>64,:3]
            if not len(samples): return
            rgb=tuple(int(v) for v in np.median(samples,axis=0))
            if rgb[1] <= max(rgb[0],rgb[2])+3:
                self.status.set('Выберите зелёную часть экрана. Esc отменяет пипетку.'); return
            self.manual=rgb; self.picking=False; self.canvas.configure(cursor='')
            self.mode.set('Результат'); self.update_key(); self.status.set('Оттенок выбран.')
            self.refresh()
        elif self.zoom:
            self.drag=(e.x,e.y,*self.pan)

    def move(self,e):
        if self.drag and self.original:
            x,y,px,py=self.drag
            self.pan=(max(0,min(1,px+(x-e.x)/self.original.width)),
                      max(0,min(1,py+(y-e.y)/self.original.height)))
            self.draw()

    def escape(self):
        if self.picking: self.picking=False; self.canvas.configure(cursor=''); self.mode.set('Результат'); self.draw()
        if self.busy: self.cancel_event.set()

    def toggle_zoom(self):
        self.zoom=not self.zoom; self.pan=(.5,.5)
        self.zoom_btn.configure(text='Вписать' if self.zoom else '1:1'); self.draw()

    def schedule_draw(self):
        if self.after_draw: self.root.after_cancel(self.after_draw)
        self.after_draw=self.root.after(35,self.draw)

    def draw(self):
        self.after_draw=None
        c=self.canvas; cw,ch=max(1,c.winfo_width()),max(1,c.winfo_height())
        c.delete('all'); self.mapping=None
        mode=self.mode.get()
        im=self.original if mode=='Исходник' else self.cut
        if im is None:
            msg='Откройте фото или видео' if not self.src and self.original is None else 'Готовлю кадр…'
            c.create_text(cw/2,ch/2,text=msg,fill='#bed0c2',font=(self.face,-18)); return
        iw,ih=im.size
        if self.zoom:
            w,h=min(cw,iw),min(ch,ih)
            x0=max(0,min(iw-w,round(self.pan[0]*iw-w/2)))
            y0=max(0,min(ih-h,round(self.pan[1]*ih-h/2)))
            shown=im.crop((x0,y0,x0+w,y0+h)); scale=1
        else:
            scale=min(cw/iw,ch/ih)
            w,h=max(1,round(iw*scale)),max(1,round(ih*scale))
            shown=im.resize((w,h),Image.Resampling.LANCZOS); x0=y0=0
        if mode=='Маска': shown=shown.getchannel('A')
        else:
            fmt=self.format_code()
            if mode=='Результат' and fmt in ('jpg','mp4'):
                shown=flatten(shown,self.fill)
            elif self.backdrop.get()=='Шахматка':
                bg=checker(w,h).copy(); bg.paste(shown,mask=shown.getchannel('A')); shown=bg
            else: shown=flatten(shown,'#f6f6f5' if self.backdrop.get()=='Светлый' else '#191919')
        self.photo=ImageTk.PhotoImage(shown)
        left,top=(cw-w)//2,(ch-h)//2
        c.create_image(left,top,anchor='nw',image=self.photo)
        self.mapping=(left,top,scale,x0,y0,w,h)

    def format_code(self):
        return next((k for k,v in LABELS.items() if v==self.format.get()),'auto')

    def format_changed(self):
        if self.format_code() in ('mp4','jpg'):
            self.fill_btn.pack(fill='x',before=self.dest_btn,pady=3)
            self.fill_btn.configure(text='Цвет подложки   '+self.fill.upper())
        else: self.fill_btn.pack_forget()
        self.draw()

    def choose_fill(self):
        _,color=colorchooser.askcolor(self.fill,title='Цвет фона для JPEG / MP4')
        if color: self.fill=color; self.format_changed()

    def choose_folder(self):
        path=filedialog.askdirectory(title='Куда сохранять результаты')
        if path: self.folder=Path(path); self.out_text.set(self.folder.name or str(self.folder))

    def run_export(self):
        if self.busy or not self.src: return
        src,cfg=self.src,self.cfg()
        fmt=output_format(src,self.format_code())
        folder=self.folder or src.path.parent
        color=self.fill
        self.busy=True; self.cancel_event.clear(); self.status.set('Обрабатываю…')
        self.progress['value']=0
        self.export_btn.config(text='Отменить экспорт',command=self.cancel_export,bg='#775244')
        self.open_button.config(state='disabled')
        def task():
            mark=0
            def progress(done,total):
                nonlocal mark
                if time.monotonic()-mark>.18:
                    self.events.put(('progress',None,(done,total)))
                    mark=time.monotonic()
            try:
                dest=export(src,folder,fmt,cfg,color,progress,self.cancel_event.is_set)
                self.events.put(('saved',None,dest))
            except Cancelled: self.events.put(('cancelled',None,None))
            except Exception as e: self.events.put(('failed',None,str(e)))
        threading.Thread(target=task,name='export',daemon=False).start()

    def cancel_export(self):
        self.cancel_event.set(); self.status.set('Отменяю экспорт…')

    def poll(self):
        try:
            while True: self.receive(*self.events.get_nowait())
        except Empty: pass
        if self.closing and not self.busy:
            self.pool.shutdown(wait=False,cancel_futures=True); self.root.destroy(); return
        self.root.after(65,self.poll)

    def receive(self,kind,version,data):
        if version is not None and version!=self.rev: return
        if kind=='load':
            self.src,self.original,self.default_key=data
            options=PHOTO_FORMATS if self.src.kind=='photo' else VIDEO_FORMATS
            self.fmtbox.configure(values=[LABELS[v] for v in options]); self.format.set(LABELS['auto'])
            self.format_changed()
            self.filename.set(self.src.path.name[:52])
            self.info.set(f'{self.original.width} × {self.original.height}')
            if self.src.kind!='photo':
                self.seekbar.configure(to=max(0,self.src.duration-1/float(self.src.rate)))
                self.seekbar.set(0)
                if self.after_seek:
                    self.root.after_cancel(self.after_seek)
                    self.after_seek = None
                self.timeline.grid(row=3,column=0,sticky='ew',pady=(0,7))
                self.time_text.set(clock(0)+' / '+clock(self.src.duration))
            self.export_btn.config(state='normal'); self.update_key(); self.refresh()
        elif kind=='frame':
            self.original=data; self.refresh()
        elif kind=='matte':
            self.cut=data; self.draw()
            if not self.busy and not self.last:
                self.status.set('Готово к экспорту.' if self.default_key or self.manual else
                                'Авто не нашло зелёный экран в первом кадре. Можно выбрать оттенок пипеткой.')
        elif kind=='error':
            self.status.set('Не удалось открыть файл или обновить кадр.')
            if not self.closing: messagebox.showerror('Предпросмотр',data)
        elif kind=='progress':
            done,total=data; self.progress['value']=min(99,100*done/total) if total else 0
            self.status.set('Обработано '+clock(done)+((' из '+clock(total)) if total else ''))
        elif kind in ('saved','failed','cancelled'):
            self.busy=False; self.export_btn.config(text='Сохранить файл',command=self.run_export,bg=ACCENT)
            self.open_button.config(state='normal')
            if kind=='saved':
                self.last=data; self.progress['value']=100; self.status.set('Сохранено · '+data.name)
                self.action.configure(text='Открыть папку',command=lambda:open_path(data.parent))
            else:
                self.progress['value']=0; self.status.set('Экспорт отменён.' if kind=='cancelled' else 'Ошибка экспорта.')
                if kind=='failed' and not self.closing: messagebox.showerror('Экспорт',data)

    def close(self):
        self.closing=True
        if self.busy: self.cancel_export()


def open_path(path):
    if sys.platform=='win32': os.startfile(str(path))
    elif sys.platform=='darwin': subprocess.Popen(['open',str(path)])
    else: subprocess.Popen(['xdg-open',str(path)])


def main():
    if sys.platform=='win32':
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError,OSError): pass
    try:
        from tkinterdnd2 import TkinterDnD
        root=TkinterDnD.Tk()
    except (ImportError,RuntimeError,tk.TclError):
        root=tk.Tk()
    studio=Studio(root)
    if len(sys.argv)>1: root.after(80,lambda:studio.open_file(sys.argv[1]))
    root.mainloop()

if __name__=='__main__':
    main()
