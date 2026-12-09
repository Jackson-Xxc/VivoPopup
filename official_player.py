"""Official video opening plus independently animated product-video layers."""
import headset_profiles as profiles
from functools import lru_cache
from pathlib import Path
import time
from PIL import Image, ImageTk, ImageChops, ImageMath, ImageFilter, ImageOps

ASSETS = Path(__file__).resolve().parent / 'assets' / 'case-motion'


def motion_layout(pose):
    """One geometry calculation shared by artwork, labels and window sizing."""
    _, left, right = pose
    expansion = max(left, right)
    # Open centrally; as an ear comes out, slide the case right and arrange
    # the two earbuds to its left. The compact panel never changes size.
    scale = 1 + (116/134-1)*expansion
    case_x = round(89 + 97*expansion)
    case_y = round(41 - 3*expansion)
    ears = {}
    batteries = {name: (x, 247)
                 for name, x in (('left', 60), ('right', 145), ('case', 260))}
    for side, amount, offset_x, out_x in (
            ('left', left, 13, 17), ('right', right, 67, 102)):
        dock_x, dock_y = case_x+offset_x*scale, case_y+6*scale
        x = round(dock_x*(1-amount) + out_x*amount)
        # A short upward arc clears the rim before settling into the left slot.
        y = round(dock_y*(1-amount) + 50*amount - 24*4*amount*(1-amount))
        ear_scale = scale*(1-amount)+amount
        ears[side] = (x, y, round(54*ear_scale), round(71*ear_scale))
    return {"height": 306, "ears": ears, "batteries": batteries,
            "case": (case_x, case_y, scale)}

@lru_cache(maxsize=48)
def asset(name):
    with Image.open(ASSETS / name) as image:
        return image.convert('RGBA')

@lru_cache(maxsize=43)
def transparent_open(frame):
    """Remove only the neutral studio matte for compositing on either theme."""
    source = asset(f'open-{frame:03d}.png')
    channels = source.convert('RGB').split()
    minimum = ImageChops.darker(ImageChops.darker(channels[0], channels[1]), channels[2])
    alpha = minimum.point(lambda x: max(0, min(255, round((250-x)*255/18))))
    denominator = alpha.point(lambda x: max(1, x))
    corrected = [ImageMath.lambda_eval(
        lambda a: (a['c']*255-252*(255-a['a']))/a['d'],
        c=channel.convert('I'), a=alpha.convert('I'), d=denominator.convert('I')).convert('L')
        for channel in channels]
    return clean_matte_edge(Image.merge('RGBA', (*corrected, alpha)))


def clean_matte_edge(image):
    """Trim the one-pixel studio-white fringe without recoloring the product."""
    result=image.copy()
    alpha=ImageOps.expand(image.getchannel('A'),border=1,fill=0).filter(ImageFilter.MinFilter(3))
    result.putalpha(alpha.crop((1,1,image.width+1,image.height+1)))
    return result


@lru_cache(maxsize=4)
def transparent_layer(name):
    return clean_matte_edge(asset(name))


@lru_cache(maxsize=48)
def tws5_layer(name):
    with Image.open(ASSETS.parent / 'tws5-black' / (name+'.png')) as image:
        return image.convert('RGBA')


def tws5_video_frame(playhead):
    first=int(playhead)
    src=tws5_layer(f'frame-{first}')
    fraction=playhead-first
    if fraction<.001 or first==72:
        return src
    following=tws5_layer(f'frame-{first+1}')
    # Interpolate premultiplied pixels to preserve the transparent product edge.
    return Image.blend(src.convert('RGBa'),following.convert('RGBa'),fraction).convert('RGBA')


def render_tws5(pose, transparent):
    lid,left,right=pose
    opening=tws5_video_frame(29+22*lid)
    if max(left,right)==0 or lid<1:
        image=opening
    else:
        def smooth(t):
            t=max(0.,min(1.,t))
            return t*t*(3-2*t)

        def travel(amount):
            return smooth((amount-.42)/.58)

        shift=round(78*travel(max(left,right)))
        # Feather across the shared centre of the lid as each recess is
        # uncovered. A hard left/right split cuts the central highlight in half.
        left_reveal=smooth(left/.14)
        right_reveal=smooth(right/.14)
        alpha=Image.new('L',(opening.width,1))
        alpha.putdata([round(255*(left_reveal+(right_reveal-left_reveal)*smooth((x-151)/10)))
                       for x in range(opening.width)])
        body=Image.composite(tws5_layer('recess'),opening,alpha.resize(opening.size))
        loose=[]
        stem_baseline = 104
        for side,amount,x,y,w,h,dx in (
                ('left',left,107,32,40,54,-158),
                ('right',right,164,5,42,58,-148)):
            if amount==0:
                continue
            lift=smooth(amount/.42)
            slide=travel(amount)
            reveal=smooth(amount/.14)
            # The video shows the buds at different depths. As they leave the
            # case, settle them into matched front-row bounds about their centres.
            ear_width=round(w+(41-w)*slide)
            ear_height=round(h+(56-h)*slide)
            ear=tws5_layer(side).resize((ear_width,ear_height),Image.Resampling.LANCZOS)
            start_x=118 if side=='left' else 161
            ex=round(start_x+(x-start_x)*lift+shift+dx*slide+(w-ear_width)/2)
            dy = stem_baseline - 56 - y
            ey=round(56+(y-56)*lift+dy*slide-68*slide*(1-slide))
            if slide<1:
                # Stems emerge from behind the front lip as they rise.
                visible=max(0,min(ear_height,round(76-ey+slide*ear_height)))
                ear=ear.crop((0,0,ear_width,visible))
            if reveal<1:
                ear.putalpha(ear.getchannel('A').point(lambda a: round(a*reveal)))
            loose.append((ear,ex,ey))
        image=Image.new('RGBA',opening.size)
        image.alpha_composite(body,(shift,0))
        for ear,x,y in loose:
            image.alpha_composite(ear,(x,y))
    if transparent:
        return image
    backing=Image.new('RGBA',image.size,(252,252,252,255))
    backing.alpha_composite(image)
    return backing


def render_pose(pose, transparent=False):
    if profiles.active == 0xc0:
        return render_tws5(pose, transparent)
    lid, left, right = pose
    layout = motion_layout(pose)
    stage = Image.new('RGBA', (312, 160), (0, 0, 0, 0) if transparent else (252, 252, 252, 255))
    if lid < 1:
        frame = 0 if lid == 0 else round(18 + lid*24)
        frame_image = transparent_open(frame) if transparent else asset(f'open-{frame:03d}.png')
        stage.alpha_composite(frame_image, (0, -56))
        return stage
    case_x, case_y, scale = layout['case']
    layer=transparent_layer if transparent else asset
    lid_image = layer('lid.png').resize((round(134*scale), round(49*scale)), Image.Resampling.LANCZOS)
    stage.alpha_composite(lid_image, (case_x, case_y))
    for side in ('left', 'right'):
        ear = layer(f'ear-{side}.png')
        x, y, w, h = layout['ears'][side]
        if ear.size != (w, h):
            ear = ear.resize((w, h), Image.Resampling.LANCZOS)
        stage.alpha_composite(ear, (x, y))
    # The front occludes the stems while they are still inside the case.
    # Its bright metallic rim is opaque too: a moving stem must not leak
    # through that rim when the white studio backdrop is keyed.
    front = layer('front.png').resize((round(134*scale), round(69*scale)), Image.Resampling.LANCZOS)
    if transparent:
        stage.alpha_composite(front, (case_x, round(case_y+45*scale)))
    else:
        opaque_front = Image.new('RGBA', front.size, (252, 252, 252, 255))
        opaque_front.alpha_composite(front)
        stage.paste(opaque_front, (case_x, round(case_y+45*scale)))
    return stage

class OfficialPlayer:
    def __init__(self, root, canvas, on_finish):
        self.root, self.canvas, self.on_finish = root, canvas, on_finish
        self.timer = None
        self.generation = 0
        self.target = None
        self.pose = (0.0, 0.0, 0.0)
        self.moving_ears = set()
        self.native_only = False
        self.current_photo = None
        self.current_image = None
        self.on_pose = None
        self.item = canvas.create_image(16, 68, anchor='nw')
        self.display('full', 0)

    def draw(self):
        if not self.native_only:
            self.current_image = render_pose(self.pose)
            self.current_photo = ImageTk.PhotoImage(self.current_image, master=self.root)
            self.canvas.itemconfigure(self.item, image=self.current_photo)
        if self.on_pose:
            self.on_pose(self.pose)

    def display(self, mode, index):
        # Used by the popup to reset a hidden, closed case.
        self.pose = (min(1.0, index / 42), 0.0, 0.0)
        self.moving_ears.clear()
        self.draw()

    def cancel(self):
        self.target = None
        self.generation += 1
        self.moving_ears.clear()
        if self.timer:
            self.root.after_cancel(self.timer)
            self.timer = None

    def play(self, action, callback=None):
        docked = action['docked']
        target = (0.0, 0.0, 0.0) if action['kind'] == 'close' else (
            1.0, float(not (docked & 1)), float(not (docked & 2)))
        if callback is None and (target == self.target or (self.timer is None and target == self.pose)):
            return
        self.cancel()
        generation = self.generation
        self.target = target
        prior = self.pose
        self.moving_ears = {name for name, index in (('left', 1), ('right', 2))
                            if prior[index] != target[index]}
        duration = 0.55 if action['kind'] in ('open', 'close') else 0.45
        video=profiles.active==0xc0
        if video:
            distance=max(abs(a-b) for a,b in zip(prior,target))
            if prior[0] != target[0]:
                duration = max(.08, (.20 if target[0] else .16) * distance)
            else:
                duration = max(.12, .66 * distance)
        # At rest the endpoint is already on screen. Present the first moving
        # video frame immediately, but keep an interrupted turn continuous.
        first_step = (1 / 22 if video and abs(prior[0] - target[0]) == 1
                      and prior[1:] == target[1:] == (0, 0) else 0)
        started = time.monotonic()

        def tick():
            if generation != self.generation:
                return
            frame_start = time.monotonic()
            progress = min(1.0, (frame_start - started) / duration)
            eased = max(first_step, progress) if video else 1-(1-progress)**3
            if video and prior[0]!=target[0] and prior[1:]!=target[1:]:
                opening=target[0]>prior[0]
                first=min(1.,2*progress)
                second=max(0.,2*progress-1)
                times=(first,second,second) if opening else (second,first,first)
            else:
                times=(eased,)*3
            self.pose=tuple(a+(b-a)*t for a,b,t in zip(prior,target,times))
            if progress == 1:
                self.moving_ears.clear()
            self.draw()
            if progress < 1:
                self.timer = self.root.after(max(1, round(16 - 1000 * (time.monotonic() - frame_start))), tick)
            else:
                self.timer = None
                self.target = None
                self.on_finish(action)
                if callback:
                    callback()
        tick()
