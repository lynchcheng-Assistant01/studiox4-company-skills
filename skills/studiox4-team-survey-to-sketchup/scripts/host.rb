# frozen_string_literal: true
require 'json'
require 'digest'
require 'tmpdir'

module X4SurveyHost
  extend self

  def pt(a)
    Geom::Point3d.new(a.map(&:mm))
  end

  def mm(pt)
    pt.to_a.map { |x| x.to_mm.round(6) }
  end

  def folder_path(folder)
    return [] unless folder
    folder_path(folder.folder) + [folder.name]
  end

  def metadata(model)
    layers = model.layers.map { |l| {name: l.name, color: l.color.to_a, folders: folder_path(l.folder), visible: l.visible?} }
    {pid: Process.pid, sketchup: Sketchup.version, units: model.options['UnitsOptions'].to_a.to_h,
     tags: layers, style: model.styles.selected_style.name, pages: model.pages.map(&:name),
     startup: model.pages.selected_page&.name}
  end

  def instance?(o)
    o.is_a?(Sketchup::ComponentInstance) || o.is_a?(Sketchup::Group)
  end

  def add_part(model, row, mats, defs)
    geo = row.fetch('geo')
    defn = defs[geo]
    unless defn
      defn = model.definitions.add(row.fetch('name') + ' ' + row.fetch('id'))
      q = defn.entities
      axis = row.fetch('axis')
      fs = row.fetch('loops').map do |loop|
        q.add_face(loop.map { |xy| pt(xy.dup.insert(axis, 0)) }) || raise('Failed to form face')
      end
      fs.drop(1).each { |face| face.erase! if face.valid? }
      face = q.grep(Sketchup::Face).max_by(&:area)
      raise 'Unexpected hole count' unless face && face.loops.length == fs.length
      face.reverse! if face.normal[axis] < 0
      face.pushpull(row.fetch('thick').mm)
      defs[geo] = defn
    end
    o = model.entities.add_instance(defn, Geom::Transformation.translation(row.fetch('pos').map(&:mm)))
    o.name = %w[code assembly name id].map { |k| row[k] }.compact.join('｜')
    o.layer = model.layers[row.fetch('tag')]
    o.material = mats.fetch(row['mat']) if row['mat']
    %w[id code name assembly zone source evidence action axis].each do |k|
      o.set_attribute('X4 Survey', k, row[k]) unless row[k].nil?
    end
    raise "Not solid: #{o.name}" unless o.manifold? && o.volume > 0
    o
  rescue StandardError => e
    raise "Part #{row['id']}: #{e.message}"
  end

  def build(m, spec, out)
    before = metadata(m)
    m.start_operation('Survey model', true)
    m.options['PageOptions']['ShowTransition'] = false
    m.active_layer = m.layers[0]
    m.pages.to_a.each { |p| m.pages.erase(p) }
    m.entities.clear!
    m.definitions.purge_unused
    m.materials.purge_unused
    m.name = spec.fetch('title')
    m.description = spec.fetch('description', '')
    m.axes.set(ORIGIN, X_AXIS, Y_AXIS, Z_AXIS)
    if spec['unit']
      u = m.options['UnitsOptions']
      u['LengthFormat'] = 0
      u['LengthUnit'] = {'mm'=>2, 'cm'=>3, 'm'=>4}.fetch(spec['unit'])
      u['LengthPrecision'] = {'mm'=>0, 'cm'=>1, 'm'=>3}.fetch(spec['unit'])
    end
    m.options['UnitsOptions']['LengthSnapEnabled'] = false
    spec.fetch('tags').each do |n, hex|
      next if m.layers[n]
      l = m.layers.add(n)
      l.color = Sketchup::Color.new(*[hex].pack('H*').unpack('C*')) if hex
    end
    spec.fetch('folders').each do |n, tags|
      f = m.layers.folders.find { |x| x.name == n } || m.layers.add_folder(n)
      tags.each do |t|
        l = m.layers[t]
        raise "Missing tag #{t}" unless l && l != m.layers[0]
        l.folder = f
      end
    end
    mats = spec.fetch('materials').to_h do |n, c|
      mat = m.materials.add(n)
      mat.color = Sketchup::Color.new(*[c[0,6]].pack('H*').unpack('C*'))
      mat.alpha = c[6,2].hex / 255.0 if c.length == 8
      [n,mat]
    end
    defs = {}
    list = spec.fetch('items').map do |r|
      layer = m.layers[r.fetch('tag')]
      raise "Tag not present or undeclared: #{r['tag']}" unless layer
      layer.visible = true
      f = layer.folder
      while f
        f.visible = true
        f = f.folder
      end
      [r, add_part(m, r, mats, defs)]
    end
    m.commit_operation
    if spec['style']=='review'
      opt = m.rendering_options
      review = {'DisplaySketchAxes'=>false, 'DisplaySectionPlanes'=>false, 'DisplaySectionCuts'=>false,
                'DrawBackEdges'=>false, 'DrawHidden'=>false, 'DrawHiddenGeometry'=>false,
                'DrawHiddenObjects'=>false, 'ModelTransparency'=>false, 'DisplayColorByLayer'=>false,
                'DrawHorizon'=>false, 'DrawGround'=>false, 'MaterialTransparency'=>true,
                'RenderMode'=>3, 'Texture'=>true, 'EdgeDisplayMode'=>1, 'EdgeColorMode'=>1,
                'DrawSilhouettes'=>false, 'ForegroundColor'=>Sketchup::Color.new(91,85,78),
                'BackgroundColor'=>Sketchup::Color.new(248,247,243)}
      review.each { |k,v| opt[k]=v if opt.keys.include?(k) }
      m.shadow_info['DisplayShadows']=false
      m.shadow_info['UseSunForAllShading']=true
      m.shadow_info['Dark']=80
      m.shadow_info['Light']=22
      m.styles.update_selected_style
    end
    view = m.active_view
    spec.fetch('scenes').each do |s|
      wanted = s.fetch('ids').to_h { |id| [id,true] }
      list.each { |r, o| o.hidden = !wanted.key?(r['id']) }
      if s['eye']
        camera = Sketchup::Camera.new(pt(s['eye']),pt(s['target']),Geom::Vector3d.new(s['up']),s.key?('fov'))
        s.key?('fov') ? camera.fov = s['fov'] : camera.height = s.fetch('height').mm
      else
        b = Geom::BoundingBox.new
        list.each { |r,o| b.add(o.bounds) if wanted.key?(r['id']) }
        camera = Sketchup::Camera.new(b.center.offset(Z_AXIS, [b.diagonal, 1.m].max), b.center, Y_AXIS, false)
        camera.height = [b.height, b.width * view.vpheight / view.vpwidth, 1.mm].max * 1.15
      end
      view.camera = camera
      view.refresh
      p = m.pages.add(s['name'])
      p.description = s.fetch('description', '')
      p.use_hidden_objects = true
      p.use_hidden_layers = true
      p.update
    end
    m.pages.selected_page = m.pages[0]
    m.selection.clear
    view.refresh
    path = File.join(out,'model.skp')
    raise 'Destination already exists' if File.exist?(path)
    raise 'Save failed' unless m.save(path)
    metadata(m).merge(template_tags: before[:tags], saved_sha256: Digest::SHA256.file(path).hexdigest)
  end

  def inspect_leaf(o, chain, model, tr, errors)
    en = o.definition.entities
    fs = en.grep(Sketchup::Face)
    ed = en.grep(Sketchup::Edge)
    key = chain.map(&:persistent_id).join('/')
    data = o.attribute_dictionary('X4 Survey')&.to_a&.to_h || {}
    id = data['id'] || o.get_attribute('X4 現況','編號') || key
    path = chain.map(&:name)
    mixed = en.length != fs.length + ed.length
    solid = !mixed && o.manifold? && o.volume > 0 && !fs.empty? && ed.all? { |e| e.faces.size == 2 }
    errors << "#{id}: not a solid leaf" unless solid
    errors << "#{id}: edges or faces have a tag" if (fs + ed).any? { |e| e.layer != model.layers[0] }
    if solid
      seen = fs.first.all_connected.grep(Sketchup::Face)
      errors << "#{id}: disconnected shells" if seen.length != fs.size
      errors << "#{id}: inconsistent face winding" if ed.any? { |e| e.reversed_in?(e.faces[0]) == e.reversed_in?(e.faces[1]) }
    end
    verts = ed.flat_map(&:vertices).uniq
    coords = verts.map { |v| mm(v.position.transform(tr)) }
    ids = verts.each_with_index.to_h
    rings = fs.map { |f| f.loops.sort_by { |l| l.outer? ? 0 : 1 }.map { |l| l.vertices.map { |v| ids.fetch(v) } } }
    parent = chain[0...-1].reduce(Geom::Transformation.new) { |t,a| t * a.transformation }
    scale = parent.xaxis.dot(parent.yaxis.cross(parent.zaxis)).abs
    {id:id, code:data['code'] || o.name.split('｜').first || key, name:o.name, path:path,
     pid:key, tag:o.layer.name, folders:folder_path(o.layer.folder), mat:o.material&.name,
     source:data['source'] || o.get_attribute('X4 現況','核對依據'), evidence:data['evidence'],
     action:data['action'] || o.get_attribute('X4 清運','處理'), axis:data['axis'],
     solid:solid, volume:solid ? (o.volume * 25.4**3 * scale).round(5) : nil,
     vertices:coords, faces:rings}
  end

  def visit(m, entities, tr, chain, records, errors)
    entities.each do |o|
      unless instance?(o)
        errors << "#{o.typename} outside solid (#{o.persistent_id})"
        next
      end
      path = chain + [o]
      transform = tr * o.transformation
      en = o.definition.entities
      if en.any? { |e| instance?(e) }
        visit(m, en, transform, path, records, errors)
      else
        records << [path, inspect_leaf(o, path, m, transform, errors)]
      end
    end
  end

  def audit(m, out, images)
    info = metadata(m)
    info[:active_eye] = mm(m.active_view.camera.eye)
    errors, records = [], []
    visit(m,m.entities,Geom::Transformation.new,[],records,errors)
    errors << 'No geometry' if records.empty?
    m.options['PageOptions']['ShowTransition'] = false
    view = m.active_view
    pages = m.pages.to_a
    pages = [nil] if pages.empty?
    scenes = pages.each_with_index.map do |page,i|
      m.pages.selected_page = page if page
      view.refresh
      ids = records.select { |chain,r| m.drawing_element_visible?(chain) }.map { |chain,r| r[:id] }
      cam = view.camera
      row = {name:page ? page.name : '(current)', ids:ids, eye:mm(cam.eye), target:mm(cam.target),
             up:cam.up.to_a, perspective:cam.perspective?,
             height:cam.perspective? ? nil : cam.height.to_mm, fov:cam.perspective? ? cam.fov : nil}
      if images
        fn = format('view-%03d.png',i+1)
        ok = view.write_image(filename:File.join(out,fn), width:1600,
                              height:(1600.0*view.vpheight/view.vpwidth).round, antialias:true)
        raise "Could not capture #{fn}" unless ok
        row[:png] = fn
      end
      row
    end
    info.merge(parts:records.map(&:last),errors:errors,scenes:scenes)
  end

  def run
    root = ENV.fetch('X4_SURVEY_RUN').dup.force_encoding('UTF-8')
    raise 'Not an isolated fixture' unless File.basename(root).start_with?('x4survey-')
    src = File.join(root,'source.skp')
    parse = ->(n) { JSON.parse(File.read(File.join(root,n), encoding:'UTF-8')) }
    cfg = parse.call('config.json')
    opened = false
    since = Time.now
    timer = UI.start_timer(0.35,true) do
      begin
        next unless File.exist?(File.join(root,'pid.json'))
        unless Process.pid == parse.call('pid.json')
          UI.stop_timer(timer)
          next
        end
        m = Sketchup.active_model
        unless m && !m.path.empty? && File.identical?(src,m.path)
          if !opened && Time.now-since > 7
            opened = true
            Sketchup.open_file(src)
          end
          next
        end
        UI.stop_timer(timer)
        File.write(File.join(root,'ready'),'1')
        raise 'Incorrect template' unless Digest::SHA256.file(src).hexdigest == cfg['sha']
        out = cfg.fetch('out')
        receipt = case cfg.fetch('job')
                  when 'probe'
                    top = m.entities.select { |o| instance?(o) }.map { |o| [o.name,o.definition.name,o.layer.name] }
                    metadata(m).merge(objects:top)
                  when 'build' then build(m,cfg.fetch('spec'),out)
                  when 'audit' then audit(m,out,cfg['images'])
                  else raise 'Unknown operation'
                  end
        receipt[:sha256] = cfg['sha']
        File.write(File.join(out,cfg['job']+'.json'),JSON.generate(receipt))
        File.write(File.join(root,'ok'),'1')
      rescue Exception => e
        UI.stop_timer(timer)
        File.write(File.join(root,'error'),e.full_message)
      end
    end
  end
end
X4SurveyHost.run
