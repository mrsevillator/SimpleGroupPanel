from .app_js import run


def test_directory_combines_connection_membership_and_search(tmp_path):
    result = run(tmp_path, """
      state.me = {perms: ["players.view"]};
      state.data = {health: {online_source:"slplayers", groups:{status:"ok"}}, counts: {players:3}, players:[
        {steam64:"76561190000000001", name:"José", online:true, group_id:"g"},
        {steam64:"76561190000000002", name:"Josefa", online:false, group_id:""},
        {uid:"missing", name:"Ana", online:false, group_id:""},
      ]};
      indexPlayers();
      function read(filter, text = "") {
        $("#player-filter").value = filter;
        state.filter = text;
        renderPlayers();
        return $("#players-count").textContent;
      }
      const counts = [read(""), read("", "jose"), read("online","jose"), read("offline"),
                      read("unknown"), read("ungrouped"), read("unknown", "jose")];
      state.data.health = {online_source:"heartbeat", groups:{status:"absent"}};
      return [counts, read("online"), $("#show-online").disabled, $("#show-groups").disabled,
              read("ungrouped"), read("unknown")];
    """)
    assert result == [["3", "2 de 3", "1 de 3", "1 de 3", "1 de 3", "2 de 3", "0 de 3"],
                      "3", True, True, "3", "3 de 3"]
